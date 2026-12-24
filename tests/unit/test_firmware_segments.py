"""Unit tests for firmware image segment extraction."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from McuBuddy.firmware_segments import (
    FirmwareSegment,
    detect_firmware_format,
    load_firmware_image,
    merge_ranges,
)


def _pack_phdr(
    offset: int,
    vaddr: int,
    paddr: int,
    filesz: int,
    memsz: int | None = None,
) -> bytes:
    return struct.pack(
        "<8I",
        1,  # PT_LOAD
        offset,
        vaddr,
        paddr,
        filesz,
        filesz if memsz is None else memsz,
        5,  # R+X
        0x1000,
    )


def _pack_ehdr(phnum: int) -> bytes:
    return struct.pack(
        "<4sBBBBB7xHHIIIIIHHHHHH",
        b"\x7fELF",
        1,  # ELFCLASS32
        1,  # ELFDATA2LSB
        1,  # EV_CURRENT
        0,  # ELFOSABI_NONE
        0,  # ABI version
        2,  # ET_EXEC
        0x28,  # EM_ARM
        1,  # EV_CURRENT
        0x08020001,  # e_entry
        52,  # e_phoff
        0,  # e_shoff
        0,  # e_flags
        52,  # e_ehsize
        32,  # e_phentsize
        phnum,  # e_phnum
        40,  # e_shentsize
        0,  # e_shnum
        0,  # e_shstrndx
    )


def _elf_single_segment(data: bytes, paddr: int, vaddr: int | None = None) -> bytes:
    vaddr = paddr if vaddr is None else vaddr
    return _pack_ehdr(1) + _pack_phdr(84, vaddr, paddr, len(data)) + data


def _elf_two_segments(
    data1: bytes,
    addr1: int,
    data2: bytes,
    addr2: int,
    filesz2: int | None = None,
) -> bytes:
    offset1 = 52 + 32 * 2
    offset2 = offset1 + len(data1)
    phdr2 = _pack_phdr(offset2, addr2, addr2, filesz2 if filesz2 is not None else len(data2))
    return (
        _pack_ehdr(2)
        + _pack_phdr(offset1, addr1, addr1, len(data1))
        + phdr2
        + data1
        + data2
    )


def test_detect_firmware_format(tmp_path: Path) -> None:
    elf_path = tmp_path / "app.out"
    elf_path.write_bytes(_elf_single_segment(b"\x00", 0x08020000))
    bin_path = tmp_path / "app.bin"
    bin_path.write_bytes(b"\x01\x02")
    hex_path = tmp_path / "app.hex"
    hex_path.write_bytes(b":00000001FF\n")

    assert detect_firmware_format(elf_path) == "elf"
    assert detect_firmware_format(bin_path) == "bin"
    assert detect_firmware_format(hex_path) == "hex"


def test_load_elf_uses_paddr_for_load_address(tmp_path: Path) -> None:
    data = b"\x11\x22\x33\x44"
    path = tmp_path / "app.out"
    path.write_bytes(_elf_single_segment(data, 0x08020000))

    image = load_firmware_image(path)

    assert image.format == "elf"
    assert image.segments == (FirmwareSegment(0x08020000, data),)
    assert image.total_size == 4


def test_load_elf_paddr_zero_falls_back_to_vaddr(tmp_path: Path) -> None:
    data = b"\xAA\xBB"
    path = tmp_path / "app.elf"
    path.write_bytes(_elf_single_segment(data, paddr=0, vaddr=0x08020000))

    image = load_firmware_image(path)

    assert image.segments == (FirmwareSegment(0x08020000, data),)


def test_load_elf_skips_nobits_segments(tmp_path: Path) -> None:
    path = tmp_path / "app.elf"
    path.write_bytes(
        _elf_two_segments(b"\x01\x02", 0x08020000, b"", 0x24000000, filesz2=0)
    )

    image = load_firmware_image(path)

    assert len(image.segments) == 1
    assert image.segments[0].address == 0x08020000


def test_load_bin_requires_address(tmp_path: Path) -> None:
    path = tmp_path / "app.bin"
    path.write_bytes(b"\x01\x02")

    with pytest.raises(ValueError, match="address is required"):
        load_firmware_image(path)


def test_load_bin_with_address(tmp_path: Path) -> None:
    path = tmp_path / "app.bin"
    path.write_bytes(b"\x01\x02")

    image = load_firmware_image(path, address=0x08020000)

    assert image.format == "bin"
    assert image.segments == (FirmwareSegment(0x08020000, b"\x01\x02"),)


def test_load_hex_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "app.hex"
    path.write_bytes(b":00000001FF\n")

    with pytest.raises(ValueError, match="not supported"):
        load_firmware_image(path)


def test_merge_ranges_coalesces_adjacent_segments() -> None:
    segments = [
        FirmwareSegment(0x08020000, b"\x01\x02\x03\x04"),
        FirmwareSegment(0x08020004, b"\x05\x06"),
    ]

    assert merge_ranges(segments) == [(0x08020000, 0x08020006)]


def test_merge_ranges_keeps_gaps_and_sorts() -> None:
    segments = [
        FirmwareSegment(0x08021000, b"\xAA\xBB"),
        FirmwareSegment(0x08020000, b"\x01\x02\x03\x04"),
    ]

    assert merge_ranges(segments) == [
        (0x08020000, 0x08020004),
        (0x08021000, 0x08021002),
    ]
