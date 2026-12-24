"""Firmware image parsing shared by probe backend ``flash_file`` hooks.

Parses a firmware file into ``(address, bytes)`` load segments:

- ELF family (``.elf``/``.axf``/``.out``, detected by magic bytes): pyelftools
  program headers, ``PT_LOAD`` segments with file-backed data; the load
  address is ``p_paddr`` (LMA — the same rule a debugger ``load`` uses, so
  ``.data`` sections whose VMA is in RAM but LMA is in flash are written to
  flash). Segments without file bytes (NOBITS, e.g. ``.bss``) are skipped.
- Raw ``.bin``: a single segment at the caller-provided base address
  (required — the tool cannot guess the link base).
- Intel HEX (``.hex``): not supported yet; raises a structured error.

The result is consumed by ``backends/probe/flash_file.py`` which composes
one erase pass + per-segment program/verify on top of backend primitives.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

ELF_MAGIC = b"\x7fELF"

BIN_ADDRESS_REQUIRED_MESSAGE = (
    "address is required for raw .bin images and must be the project's link "
    "base address (e.g. the vector-table address from the linker "
    "configuration); the tool cannot guess it."
)


@dataclass(frozen=True)
class FirmwareSegment:
    """One file-backed load segment: destination address and bytes."""

    address: int
    data: bytes


@dataclass(frozen=True)
class FirmwareImage:
    """Parsed firmware image: format plus ordered load segments."""

    path: str
    format: str  # "elf" or "bin"
    segments: tuple[FirmwareSegment, ...]

    @property
    def total_size(self) -> int:
        return sum(len(segment.data) for segment in self.segments)


def detect_firmware_format(path: str | Path) -> str:
    """Classify a firmware file as "elf", "bin", or "hex".

    ELF is detected by magic bytes so misnamed files (.out/.axf/custom
    suffixes) still parse; .hex is reported so callers can explain that it
    is not yet supported.
    """
    image_path = Path(path)
    if image_path.suffix.lower() in {".hex", ".ihex"}:
        return "hex"
    with open(image_path, "rb") as stream:
        head = stream.read(len(ELF_MAGIC))
    return "elf" if head == ELF_MAGIC else "bin"


def load_firmware_image(path: str | Path, address: int | None = None) -> FirmwareImage:
    """Parse a firmware file into ordered ``(address, bytes)`` load segments."""
    image_path = Path(path)
    image_format = detect_firmware_format(image_path)

    if image_format == "hex":
        raise ValueError(
            "Intel HEX (.hex) images are not supported yet; convert the image "
            "to ELF or raw .bin (IAR/GCC both emit ELF-family output)."
        )

    if image_format == "elf":
        segments = _load_elf_segments(image_path)
        if not segments:
            raise ValueError(
                f"No loadable segments with file data found in ELF image: {image_path}"
            )
        return FirmwareImage(str(image_path), "elf", tuple(segments))

    if address is None:
        raise ValueError(BIN_ADDRESS_REQUIRED_MESSAGE)
    data = image_path.read_bytes()
    if not data:
        raise ValueError("Firmware image must not be empty.")
    return FirmwareImage(str(image_path), "bin", (FirmwareSegment(int(address), data),))


def merge_ranges(segments: Iterable[FirmwareSegment]) -> list[tuple[int, int]]:
    """Merge segment ranges into sorted non-overlapping ``[start, end)`` runs.

    Adjacent or overlapping segments coalesce so the flash erase pass needs
    one call per contiguous run instead of one per segment.
    """
    ordered = sorted(segments, key=lambda segment: segment.address)
    if not ordered:
        return []

    merged: list[tuple[int, int]] = []
    run_start = ordered[0].address
    run_end = run_start + len(ordered[0].data)
    for segment in ordered[1:]:
        start = segment.address
        end = start + len(segment.data)
        if start <= run_end:
            run_end = max(run_end, end)
        else:
            merged.append((run_start, run_end))
            run_start, run_end = start, end
    merged.append((run_start, run_end))
    return merged


def _load_elf_segments(path: Path) -> list[FirmwareSegment]:
    from elftools.elf.elffile import ELFFile

    segments: list[FirmwareSegment] = []
    with open(path, "rb") as stream:
        elf = ELFFile(stream)
        for segment in elf.iter_segments():
            if segment["p_type"] != "PT_LOAD":
                continue
            file_size = int(segment["p_filesz"])
            if file_size <= 0:
                continue
            # LMA first; fall back to VMA for images whose paddr is unset.
            load_address = int(segment["p_paddr"])
            if load_address == 0:
                load_address = int(segment["p_vaddr"])
            data = segment.data()
            if len(data) != file_size:
                raise ValueError(
                    f"ELF segment at {hex(load_address)} declared {file_size} "
                    f"byte(s) but yielded {len(data)}"
                )
            segments.append(FirmwareSegment(load_address, data))

    segments.sort(key=lambda segment: segment.address)
    return segments
