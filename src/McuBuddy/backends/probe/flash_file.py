"""Shared ``flash_file`` composition for probe backends.

Parses a firmware image into ``(address, bytes)`` segments, then runs one
erase pass → per-segment program → per-segment verify → reset on top of the
backend's existing flash primitives — mirroring how IDE tools load a linked
image: contiguous segment ranges merge into a single erase call, and ELF
images carry their own load addresses (program-header LMA), so no base
address guessing.

Contract notes for backend implementors:
- Parse/validation errors (unknown format, .hex, missing .bin address) raise;
  the MCP tool layer converts exceptions into structured error results.
- Connection errors still raise from the first primitive call (each backend's
  ``erase_flash`` checks connectivity outside its try block), preserving the
  backend convention.
- Primitive operation failures return the backend's
  ``{"status": "error", ...}`` dict augmented with ``failed_stage`` context.
"""

from __future__ import annotations

from typing import Any

from ...firmware_segments import FirmwareSegment, load_firmware_image, merge_ranges


def _stage_error(
    stage: str,
    result: dict[str, Any],
    segment: FirmwareSegment | None = None,
) -> dict[str, Any]:
    detail = str(result.get("summary", result))
    message = f"flash_file failed at stage '{stage}'"
    if segment is not None:
        message += f" for segment at {hex(segment.address)}"
    return {
        **result,
        "status": "error",
        "summary": f"{message}: {detail}",
        "failed_stage": stage,
    }


class FlashFileSegmentsMixin:
    """Adds ``flash_file`` to a ProbeBackend via erase/program/verify/reset primitives."""

    def flash_file(
        self,
        path: str,
        *,
        address: int | None,
        erase_mode: str = "sector",
        verify: bool = True,
        reset_after: bool = True,
    ) -> dict[str, Any]:
        if erase_mode not in {"sector", "chip"}:
            raise ValueError("erase_mode must be 'sector' or 'chip'.")

        image = load_firmware_image(path, address=address)
        address_ignored = address is not None and image.format == "elf"

        # One erase pass per contiguous range (usually a single call).
        erase_results: list[dict[str, Any]] = []
        if erase_mode == "chip":
            result = self.erase_flash(chip_erase=True)
            if result.get("status") != "ok":
                return _stage_error("erase", result)
            erase_results.append(result)
        else:
            for start, end in merge_ranges(image.segments):
                result = self.erase_flash(start_address=start, end_address=end)
                if result.get("status") != "ok":
                    return _stage_error("erase", result)
                erase_results.append(result)

        segment_reports: list[dict[str, Any]] = []
        for segment in image.segments:
            result = self.program_flash(segment.address, segment.data, verify=False)
            if result.get("status") != "ok":
                return _stage_error("program", result, segment)
            segment_reports.append(
                {"address": hex(segment.address), "size": len(segment.data)}
            )

        verified = False
        if verify:
            for segment in image.segments:
                result = self.verify_flash(segment.address, segment.data)
                if result.get("status") != "ok" or not result.get("match", False):
                    return _stage_error("verify", result, segment)
            for report in segment_reports:
                report["verified"] = True
            verified = True

        if reset_after:
            result = self.reset(halt=False)
            if result.get("status") != "ok":
                return _stage_error("reset", result)

        summary = (
            f"Flashed {image.format.upper()} image: {len(image.segments)} "
            f"segment(s), {image.total_size} byte(s); erase_mode={erase_mode}, "
            f"verified={verified}, reset={reset_after}."
        )
        if address_ignored:
            summary += (
                " The address argument was ignored: ELF images carry their own"
                " load addresses (program-header LMA)."
            )
        return {
            "status": "ok",
            "summary": summary,
            "image_format": image.format,
            "erase_mode": erase_mode,
            "verified": verified,
            "reset_after": reset_after,
            "segment_count": len(image.segments),
            "total_size": image.total_size,
            "segments": segment_reports,
            "erase_results": erase_results,
        }
