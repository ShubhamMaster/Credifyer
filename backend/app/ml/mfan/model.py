"""MFAN — Multi-Level Features Attention Network.

Implementation of the project's base paper:

    Y. Xu, et al. "MFAN: Multi-Level Features Attention Network for Fake
    Certificate Image Detection." *Entropy* 24(1):118, 2022.

The paper's core argument is that certificate forgery evidence lives at
*different scales*: enhancement artefacts are high-frequency and local, splice
boundaries are mid-level edge discontinuities, and copy-move/removal show up as
larger structural inconsistencies. A network that classifies only from its
deepest features throws the first two away. MFAN therefore attends to features
at every level and fuses them.

Three parts, mirroring that argument:

    1. SRM noise-residual front end
       Fixed high-pass filters that suppress image *content* and expose the
       noise/artefact layer. Forensic networks trained on raw RGB tend to learn
       the certificate's design rather than its manipulation; this prevents it.

    2. Multi-level feature extraction with attention
       Four residual stages, each followed by an attention block that reweights
       channels (which artefact types matter) and spatial positions (where the
       evidence is).

    3. Multi-level fusion and classification
       Every stage's attended features are pooled and concatenated, so the
       classifier sees all scales rather than only the deepest.

The module imports torch lazily at call time, so the rest of the backend runs
with torch absent — the forensic stage degrades to classical methods instead
(see app/ml/registry.py).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    import torch
    import torch.nn as nn

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    TORCH_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    TORCH_AVAILABLE = False

    # Minimal stand-in so `class X(nn.Module)` does not explode at import time.
    class _Missing:
        def __getattr__(self, name: str) -> type:
            return type("_MissingModule", (), {"__init__": lambda self, *a, **k: None})

    nn = _Missing()  # type: ignore[assignment]
    F = _Missing()  # type: ignore[assignment]


# SRM (Spatial Rich Model) high-pass kernels. These are FIXED, not learned —
# the paper's point is to force the network onto the residual domain from layer
# one, and a learnable front end would simply relearn content features.
SRM_KERNELS: list[list[list[float]]] = [
    # 1st-order horizontal difference
    [
        [0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0],
        [0, 1, -2, 1, 0],
        [0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0],
    ],
    # 2nd-order Laplacian-like
    [
        [0, 0, 0, 0, 0],
        [0, -1, 2, -1, 0],
        [0, 2, -4, 2, 0],
        [0, -1, 2, -1, 0],
        [0, 0, 0, 0, 0],
    ],
    # 3rd-order / SQUARE 5x5
    [
        [-1, 2, -2, 2, -1],
        [2, -6, 8, -6, 2],
        [-2, 8, -12, 8, -2],
        [2, -6, 8, -6, 2],
        [-1, 2, -2, 2, -1],
    ],
]

# Per-kernel normalisers, keeping the three residual channels on a comparable
# scale so none dominates the first convolution.
SRM_NORMALISERS: list[float] = [2.0, 4.0, 12.0]


if TORCH_AVAILABLE:

    class SRMConv(nn.Module):
        """Fixed high-pass front end producing a noise residual.

        Weights are registered as a buffer, not a parameter: they must survive
        `state_dict` round-trips and device moves, but must never receive
        gradient.
        """

        def __init__(self) -> None:
            super().__init__()
            kernels = torch.zeros(3, 3, 5, 5, dtype=torch.float32)
            for index, (kernel, normaliser) in enumerate(
                zip(SRM_KERNELS, SRM_NORMALISERS, strict=True)
            ):
                weights = torch.tensor(kernel, dtype=torch.float32) / normaliser
                # Same filter on each RGB channel: the residual is a property
                # of the sensor/compression pipeline, not of colour.
                for channel in range(3):
                    kernels[index, channel] = weights

            self.register_buffer("srm_weight", kernels)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            residual = F.conv2d(x, self.srm_weight, stride=1, padding=2)
            # Clamp: SRM responses have heavy tails and a handful of extreme
            # values otherwise dominate the downstream batch-norm statistics.
            return torch.clamp(residual, -3.0, 3.0)

    class ChannelAttention(nn.Module):
        """Squeeze-and-excitation style channel reweighting.

        Answers "which artefact types matter here?". Average and max pooling
        are both used: average captures the diffuse residual level, max
        captures localised spikes, which is exactly where a splice lives.
        """

        def __init__(self, channels: int, reduction: int = 16) -> None:
            super().__init__()
            hidden = max(8, channels // reduction)
            self.mlp = nn.Sequential(
                nn.Linear(channels, hidden, bias=False),
                nn.ReLU(inplace=True),
                nn.Linear(hidden, channels, bias=False),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            batch, channels, _height, _width = x.shape
            avg = self.mlp(F.adaptive_avg_pool2d(x, 1).view(batch, channels))
            mx = self.mlp(F.adaptive_max_pool2d(x, 1).view(batch, channels))
            weights = torch.sigmoid(avg + mx).view(batch, channels, 1, 1)
            return x * weights

    class SpatialAttention(nn.Module):
        """Spatial reweighting — "where in the document is the evidence?"."""

        def __init__(self, kernel_size: int = 7) -> None:
            super().__init__()
            self.conv = nn.Conv2d(
                2, 1, kernel_size, padding=kernel_size // 2, bias=False
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            avg = torch.mean(x, dim=1, keepdim=True)
            mx, _indices = torch.max(x, dim=1, keepdim=True)
            attention = torch.sigmoid(self.conv(torch.cat([avg, mx], dim=1)))
            return x * attention

    class AttentionBlock(nn.Module):
        """Channel attention then spatial attention, applied in sequence."""

        def __init__(self, channels: int, reduction: int = 16) -> None:
            super().__init__()
            self.channel = ChannelAttention(channels, reduction)
            self.spatial = SpatialAttention()

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.spatial(self.channel(x))

    class ResidualStage(nn.Module):
        """Two 3x3 convolutions with a projected identity shortcut."""

        def __init__(self, in_channels: int, out_channels: int, stride: int = 2) -> None:
            super().__init__()
            self.conv1 = nn.Conv2d(
                in_channels, out_channels, 3, stride=stride, padding=1, bias=False
            )
            self.bn1 = nn.BatchNorm2d(out_channels)
            self.conv2 = nn.Conv2d(
                out_channels, out_channels, 3, stride=1, padding=1, bias=False
            )
            self.bn2 = nn.BatchNorm2d(out_channels)

            self.shortcut: nn.Module = nn.Identity()
            if stride != 1 or in_channels != out_channels:
                self.shortcut = nn.Sequential(
                    nn.Conv2d(in_channels, out_channels, 1, stride=stride, bias=False),
                    nn.BatchNorm2d(out_channels),
                )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            identity = self.shortcut(x)
            out = F.relu(self.bn1(self.conv1(x)), inplace=True)
            out = self.bn2(self.conv2(out))
            return F.relu(out + identity, inplace=True)

    class MFAN(nn.Module):
        """Multi-Level Features Attention Network.

        Args:
            num_classes: 2 — authentic vs manipulated.
            base_channels: width of stage 1; later stages double it.
            dropout: applied before the classifier. Forgery datasets are small,
                so regularisation matters more than usual.
        """

        def __init__(
            self,
            num_classes: int = 2,
            base_channels: int = 32,
            dropout: float = 0.4,
            use_srm: bool = True,
        ) -> None:
            super().__init__()
            self.use_srm = use_srm

            self.srm = SRMConv() if use_srm else None
            # With SRM the stem sees 3 residual + 3 RGB channels: the residual
            # carries the artefacts, the RGB retains the structural context
            # needed to tell a manipulated seal from a noisy background.
            stem_in = 6 if use_srm else 3

            self.stem = nn.Sequential(
                nn.Conv2d(stem_in, base_channels, 3, stride=1, padding=1, bias=False),
                nn.BatchNorm2d(base_channels),
                nn.ReLU(inplace=True),
            )

            widths = [
                base_channels,
                base_channels * 2,
                base_channels * 4,
                base_channels * 8,
            ]

            self.stage1 = ResidualStage(base_channels, widths[0], stride=2)
            self.stage2 = ResidualStage(widths[0], widths[1], stride=2)
            self.stage3 = ResidualStage(widths[1], widths[2], stride=2)
            self.stage4 = ResidualStage(widths[2], widths[3], stride=2)

            self.attn1 = AttentionBlock(widths[0])
            self.attn2 = AttentionBlock(widths[1])
            self.attn3 = AttentionBlock(widths[2])
            self.attn4 = AttentionBlock(widths[3])

            # Each level is projected to a common width before fusion, so no
            # single level dominates purely by having more channels.
            self.fusion_dim = base_channels * 2
            self.project1 = nn.Conv2d(widths[0], self.fusion_dim, 1, bias=False)
            self.project2 = nn.Conv2d(widths[1], self.fusion_dim, 1, bias=False)
            self.project3 = nn.Conv2d(widths[2], self.fusion_dim, 1, bias=False)
            self.project4 = nn.Conv2d(widths[3], self.fusion_dim, 1, bias=False)

            self.classifier = nn.Sequential(
                nn.Linear(self.fusion_dim * 4, 256),
                nn.BatchNorm1d(256),
                nn.ReLU(inplace=True),
                nn.Dropout(dropout),
                nn.Linear(256, 64),
                nn.ReLU(inplace=True),
                nn.Dropout(dropout * 0.5),
                nn.Linear(64, num_classes),
            )

            self._initialise_weights()

        def _initialise_weights(self) -> None:
            for module in self.modules():
                if isinstance(module, nn.Conv2d):
                    nn.init.kaiming_normal_(
                        module.weight, mode="fan_out", nonlinearity="relu"
                    )
                elif isinstance(module, (nn.BatchNorm2d, nn.BatchNorm1d)):
                    nn.init.constant_(module.weight, 1)
                    nn.init.constant_(module.bias, 0)
                elif isinstance(module, nn.Linear):
                    nn.init.normal_(module.weight, 0, 0.01)
                    if module.bias is not None:
                        nn.init.constant_(module.bias, 0)

            # Re-fix the SRM buffer: _initialise_weights runs over all modules
            # and must not disturb the fixed high-pass kernels.
            if self.srm is not None:
                srm = SRMConv()
                self.srm.srm_weight.copy_(srm.srm_weight)

        def extract_features(self, x: torch.Tensor) -> list[torch.Tensor]:
            """Return the attended feature map from each of the four stages."""
            if self.srm is not None:
                x = torch.cat([self.srm(x), x], dim=1)

            x = self.stem(x)

            f1 = self.attn1(self.stage1(x))
            f2 = self.attn2(self.stage2(f1))
            f3 = self.attn3(self.stage3(f2))
            f4 = self.attn4(self.stage4(f3))
            return [f1, f2, f3, f4]

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            features = self.extract_features(x)
            projections = [
                self.project1(features[0]),
                self.project2(features[1]),
                self.project3(features[2]),
                self.project4(features[3]),
            ]
            # Global average pool each level, then concatenate: this is the
            # multi-level fusion the paper's name refers to.
            pooled = [
                F.adaptive_avg_pool2d(p, 1).flatten(1) for p in projections
            ]
            return self.classifier(torch.cat(pooled, dim=1))

        @torch.no_grad()
        def predict_proba(self, x: torch.Tensor) -> torch.Tensor:
            """Probability that each input was manipulated (class index 1)."""
            self.eval()
            return F.softmax(self.forward(x), dim=1)[:, 1]

        def attention_map(self, x: torch.Tensor) -> torch.Tensor:
            """Coarse spatial heat map of where the network is attending.

            Used to show a reviewer *which part of the certificate* drove the
            model's score — without it, MFAN's contribution is unexplainable,
            which would undercut the project's auditability goal.
            """
            with torch.no_grad():
                self.eval()
                features = self.extract_features(x)
                # Stage 2 balances spatial resolution against semantic content.
                energy = features[1].abs().mean(dim=1, keepdim=True)
                energy = F.interpolate(
                    energy, size=x.shape[-2:], mode="bilinear", align_corners=False
                )
                flat = energy.flatten(1)
                minimum = flat.min(dim=1, keepdim=True).values.view(-1, 1, 1, 1)
                maximum = flat.max(dim=1, keepdim=True).values.view(-1, 1, 1, 1)
                return (energy - minimum) / (maximum - minimum + 1e-8)

    def build_mfan(
        num_classes: int = 2,
        base_channels: int = 32,
        dropout: float = 0.4,
        use_srm: bool = True,
    ) -> MFAN:
        """Construct an MFAN model."""
        return MFAN(
            num_classes=num_classes,
            base_channels=base_channels,
            dropout=dropout,
            use_srm=use_srm,
        )

    def count_parameters(model: nn.Module) -> int:
        return sum(p.numel() for p in model.parameters() if p.requires_grad)

else:  # pragma: no cover - torch absent

    def build_mfan(*_args: object, **_kwargs: object) -> None:
        raise ImportError(
            "PyTorch is required for the MFAN model. Install it with: "
            "pip install -r requirements-ml.txt"
        )

    def count_parameters(*_args: object, **_kwargs: object) -> int:
        raise ImportError("PyTorch is required for the MFAN model.")
