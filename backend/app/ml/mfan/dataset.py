"""Dataset loading and synthetic forgery generation for MFAN training.

Two dataset classes:

    CertificateForgeryDataset
        Reads a real labelled corpus laid out as authentic/ and manipulated/.

    SyntheticForgeryDataset
        Generates manipulations on the fly from authentic certificates only.

The second exists because the practical obstacle to reproducing the base paper
is data: labelled fake-certificate corpora are not publicly distributable, and
a student project cannot collect thousands of genuine forgeries. Synthesising
the four manipulation families the paper targets — copy-move, splicing,
removal and enhancement — from authentic documents gives a balanced training
set from an unlabelled pile of real certificates.

Synthetic data trains a detector for *synthetic* manipulation, which is a
weaker claim than detecting real-world forgery. The training report says so,
and the evaluation split should include real forgeries wherever any are
available.
"""

from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

logger = logging.getLogger(__name__)

try:
    import torch
    from torch.utils.data import Dataset

    TORCH_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    TORCH_AVAILABLE = False
    Dataset = object  # type: ignore[assignment,misc]

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

# Must match app/ml/registry.py._to_tensor, or inference silently sees a
# different distribution from training.
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)

ManipulationType = Literal["copy_move", "splice", "removal", "enhancement"]


def list_images(directory: Path) -> list[Path]:
    """All image files under a directory, recursively and deterministically."""
    if not directory.exists():
        return []
    return sorted(
        path
        for path in directory.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )


# ------------------------------------------------- synthetic manipulations ---


def apply_copy_move(image: Image.Image, rng: random.Random) -> Image.Image:
    """Copy a region and paste it elsewhere in the same image.

    Mirrors the real attack: duplicating a signature, a seal, or a block of
    text within a certificate.
    """
    result = image.copy()
    width, height = result.size

    patch_w = rng.randint(max(16, width // 12), max(24, width // 5))
    patch_h = rng.randint(max(16, height // 12), max(24, height // 5))
    patch_w, patch_h = min(patch_w, width - 2), min(patch_h, height - 2)

    src_x = rng.randint(0, width - patch_w - 1)
    src_y = rng.randint(0, height - patch_h - 1)
    patch = result.crop((src_x, src_y, src_x + patch_w, src_y + patch_h))

    # Retry until the destination is far enough away to be a real duplication
    # rather than a near-overlap that is visually indistinguishable.
    for _attempt in range(12):
        dst_x = rng.randint(0, width - patch_w - 1)
        dst_y = rng.randint(0, height - patch_h - 1)
        if abs(dst_x - src_x) > patch_w or abs(dst_y - src_y) > patch_h:
            break
    else:
        dst_x, dst_y = src_x, src_y

    # Real forgers rotate/scale slightly to hide the paste, so train on that.
    if rng.random() < 0.4:
        angle = rng.uniform(-8, 8)
        patch = patch.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
    if rng.random() < 0.3:
        scale = rng.uniform(0.9, 1.1)
        patch = patch.resize(
            (max(4, int(patch_w * scale)), max(4, int(patch_h * scale))),
            Image.Resampling.BICUBIC,
        )

    result.paste(patch, (dst_x, dst_y))
    return result


def apply_splice(
    image: Image.Image, donor: Image.Image, rng: random.Random
) -> Image.Image:
    """Paste a region from a *different* certificate into this one.

    The classic forgery: lifting a name, a date or an organisation's letterhead
    from one document onto another.
    """
    result = image.copy()
    width, height = result.size

    patch_w = rng.randint(max(20, width // 10), max(32, width // 4))
    patch_h = rng.randint(max(16, height // 14), max(24, height // 6))
    patch_w, patch_h = min(patch_w, width - 2), min(patch_h, height - 2)

    donor = donor.convert("RGB")
    if donor.width < patch_w + 2 or donor.height < patch_h + 2:
        donor = donor.resize(
            (max(patch_w + 4, donor.width), max(patch_h + 4, donor.height)),
            Image.Resampling.BICUBIC,
        )

    src_x = rng.randint(0, donor.width - patch_w - 1)
    src_y = rng.randint(0, donor.height - patch_h - 1)
    patch = donor.crop((src_x, src_y, src_x + patch_w, src_y + patch_h))

    dst_x = rng.randint(0, width - patch_w - 1)
    dst_y = rng.randint(0, height - patch_h - 1)

    # Feathered edges half the time: a hard-edged paste is trivially
    # detectable, and a detector trained only on those never generalises.
    if rng.random() < 0.5:
        mask = Image.new("L", (patch_w, patch_h), 255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=rng.uniform(1.0, 3.0)))
        result.paste(patch, (dst_x, dst_y), mask)
    else:
        result.paste(patch, (dst_x, dst_y))

    return result


def apply_removal(image: Image.Image, rng: random.Random) -> Image.Image:
    """Erase a region by inpainting it from its surroundings.

    Models deleting an inconvenient line — a grade, a date, a condition.
    """
    import cv2

    array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    height, width = array.shape[:2]

    patch_w = rng.randint(max(20, width // 12), max(30, width // 6))
    patch_h = rng.randint(max(10, height // 20), max(18, height // 10))
    x = rng.randint(0, max(0, width - patch_w - 1))
    y = rng.randint(0, max(0, height - patch_h - 1))

    mask = np.zeros((height, width), dtype=np.uint8)
    mask[y : y + patch_h, x : x + patch_w] = 255

    method = cv2.INPAINT_TELEA if rng.random() < 0.5 else cv2.INPAINT_NS
    inpainted = cv2.inpaint(array, mask, inpaintRadius=3, flags=method)
    return Image.fromarray(inpainted)


def apply_enhancement(image: Image.Image, rng: random.Random) -> Image.Image:
    """Locally retouch a region: brightness, contrast, sharpness or blur.

    The subtlest family, and the one classical methods miss most often — which
    is precisely where a learned detector earns its place.
    """
    result = image.copy()
    width, height = result.size

    patch_w = rng.randint(max(24, width // 8), max(40, width // 3))
    patch_h = rng.randint(max(16, height // 10), max(28, height // 4))
    patch_w, patch_h = min(patch_w, width - 2), min(patch_h, height - 2)

    x = rng.randint(0, width - patch_w - 1)
    y = rng.randint(0, height - patch_h - 1)
    box = (x, y, x + patch_w, y + patch_h)
    region = result.crop(box)

    operation = rng.choice(["brightness", "contrast", "sharpness", "blur", "noise"])
    if operation == "brightness":
        region = ImageEnhance.Brightness(region).enhance(rng.uniform(0.7, 1.35))
    elif operation == "contrast":
        region = ImageEnhance.Contrast(region).enhance(rng.uniform(0.7, 1.4))
    elif operation == "sharpness":
        region = ImageEnhance.Sharpness(region).enhance(rng.uniform(0.3, 2.5))
    elif operation == "blur":
        region = region.filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 1.8)))
    else:
        patch = np.asarray(region, dtype=np.float32)
        patch += np.random.normal(0, rng.uniform(3, 9), patch.shape)
        region = Image.fromarray(np.clip(patch, 0, 255).astype(np.uint8))

    result.paste(region, box)
    return result


def manipulate(
    image: Image.Image,
    donor: Image.Image | None,
    rng: random.Random,
    kinds: tuple[ManipulationType, ...] = (
        "copy_move",
        "splice",
        "removal",
        "enhancement",
    ),
) -> tuple[Image.Image, ManipulationType]:
    """Apply one randomly chosen manipulation family."""
    available = list(kinds)
    if donor is None and "splice" in available:
        available.remove("splice")
    if not available:
        available = ["copy_move"]

    kind: ManipulationType = rng.choice(available)  # type: ignore[assignment]

    try:
        if kind == "copy_move":
            return apply_copy_move(image, rng), kind
        if kind == "splice" and donor is not None:
            return apply_splice(image, donor, rng), kind
        if kind == "removal":
            return apply_removal(image, rng), kind
        return apply_enhancement(image, rng), kind
    except Exception as exc:  # pragma: no cover - keep training alive
        logger.warning("Manipulation %s failed (%s); falling back to copy-move", kind, exc)
        return apply_copy_move(image, rng), "copy_move"


# ---------------------------------------------------------------- datasets ---

if TORCH_AVAILABLE:

    def build_transforms(input_size: int, training: bool) -> Any:
        """Augmentation and normalisation pipeline.

        Deliberately excludes colour jitter, heavy blur and JPEG-destroying
        augmentation: those wipe out exactly the compression and noise
        artefacts the model is supposed to detect. Only geometry is augmented.
        """
        from torchvision import transforms

        if training:
            return transforms.Compose(
                [
                    transforms.Resize((input_size, input_size)),
                    transforms.RandomHorizontalFlip(p=0.5),
                    transforms.RandomVerticalFlip(p=0.1),
                    transforms.ToTensor(),
                    transforms.Normalize(IMAGENET_MEAN, IMAGENET_STD),
                ]
            )

        return transforms.Compose(
            [
                transforms.Resize((input_size, input_size)),
                transforms.ToTensor(),
                transforms.Normalize(IMAGENET_MEAN, IMAGENET_STD),
            ]
        )

    class CertificateForgeryDataset(Dataset):
        """A real labelled corpus.

        Expected layout::

            data_dir/
                authentic/     *.jpg   -> label 0
                manipulated/   *.jpg   -> label 1
        """

        def __init__(
            self,
            data_dir: str | Path,
            input_size: int = 256,
            training: bool = True,
        ) -> None:
            self.data_dir = Path(data_dir)
            self.transform = build_transforms(input_size, training)

            authentic = list_images(self.data_dir / "authentic")
            manipulated = list_images(self.data_dir / "manipulated")

            if not authentic and not manipulated:
                raise FileNotFoundError(
                    f"No images found under {self.data_dir}. Expected "
                    f"'{self.data_dir}/authentic' and "
                    f"'{self.data_dir}/manipulated' subdirectories."
                )

            self.samples: list[tuple[Path, int]] = [
                *((path, 0) for path in authentic),
                *((path, 1) for path in manipulated),
            ]

            logger.info(
                "Loaded %d authentic and %d manipulated images from %s",
                len(authentic),
                len(manipulated),
                self.data_dir,
            )

        def __len__(self) -> int:
            return len(self.samples)

        def __getitem__(self, index: int) -> tuple[Any, int]:
            path, label = self.samples[index]
            try:
                image = Image.open(path).convert("RGB")
            except Exception as exc:  # pragma: no cover - corrupt file
                logger.warning("Could not read %s (%s); substituting blank", path, exc)
                image = Image.new("RGB", (256, 256), (255, 255, 255))
            return self.transform(image), label

        @property
        def class_counts(self) -> dict[str, int]:
            labels = [label for _path, label in self.samples]
            return {
                "authentic": labels.count(0),
                "manipulated": labels.count(1),
            }

    class SyntheticForgeryDataset(Dataset):
        """Balanced dataset built from authentic certificates alone.

        Every authentic image yields two samples: itself (label 0) and a
        manipulated copy (label 1), guaranteeing a 50/50 class balance without
        any collected forgeries.

        Manipulation is deterministic per index — seeded by the index — so an
        epoch is reproducible and validation is stable across runs, while
        different indices still see different manipulations.
        """

        def __init__(
            self,
            source_dir: str | Path,
            input_size: int = 256,
            training: bool = True,
            seed: int = 42,
            kinds: tuple[ManipulationType, ...] = (
                "copy_move",
                "splice",
                "removal",
                "enhancement",
            ),
        ) -> None:
            self.source_dir = Path(source_dir)
            self.transform = build_transforms(input_size, training)
            self.seed = seed
            self.kinds = kinds

            self.paths = list_images(self.source_dir)
            if not self.paths:
                raise FileNotFoundError(
                    f"No images found under {self.source_dir}. Point "
                    "--synthetic-dir at a folder of authentic certificates."
                )

            logger.info(
                "Synthetic dataset: %d source images -> %d samples",
                len(self.paths),
                len(self.paths) * 2,
            )

        def __len__(self) -> int:
            return len(self.paths) * 2

        def __getitem__(self, index: int) -> tuple[Any, int]:
            source_index = index // 2
            is_manipulated = index % 2 == 1
            path = self.paths[source_index]

            try:
                image = Image.open(path).convert("RGB")
            except Exception as exc:  # pragma: no cover - corrupt file
                logger.warning("Could not read %s (%s); substituting blank", path, exc)
                image = Image.new("RGB", (256, 256), (255, 255, 255))

            if not is_manipulated:
                return self.transform(image), 0

            rng = random.Random(self.seed + index)

            donor: Image.Image | None = None
            if "splice" in self.kinds and len(self.paths) > 1:
                donor_index = rng.randrange(len(self.paths) - 1)
                if donor_index >= source_index:
                    donor_index += 1  # never splice an image into itself
                try:
                    donor = Image.open(self.paths[donor_index]).convert("RGB")
                except Exception:
                    donor = None

            manipulated, _kind = manipulate(image, donor, rng, self.kinds)
            return self.transform(manipulated), 1

        @property
        def class_counts(self) -> dict[str, int]:
            return {"authentic": len(self.paths), "manipulated": len(self.paths)}

    def split_dataset(
        dataset: Dataset, val_fraction: float = 0.2, seed: int = 42
    ) -> tuple[Any, Any]:
        """Reproducible train/validation split."""
        from torch.utils.data import random_split

        total = len(dataset)  # type: ignore[arg-type]
        val_size = max(1, int(total * val_fraction))
        train_size = total - val_size
        generator = torch.Generator().manual_seed(seed)
        return random_split(dataset, [train_size, val_size], generator=generator)

else:  # pragma: no cover - torch absent

    def build_transforms(*_args: object, **_kwargs: object) -> Any:
        raise ImportError(
            "PyTorch and torchvision are required. "
            "Install with: pip install -r requirements-ml.txt"
        )

    class CertificateForgeryDataset:  # type: ignore[no-redef]
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise ImportError("PyTorch is required for MFAN datasets.")

    class SyntheticForgeryDataset:  # type: ignore[no-redef]
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise ImportError("PyTorch is required for MFAN datasets.")
