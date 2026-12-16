"""Identify the device that recorded an activity from its original FIT file.

Garmin's activity JSON names only the manufacturer, so the device model comes from
the `file_id` message at the start of the activity's original FIT file, decoded with
Garmin's FIT SDK. Garmin's API brand guidelines ask for a "Garmin [device model]"
attribution, which `display_name` provides.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any

from garmin_fit_sdk import Decoder, Stream

FILE_ID = 0

# Garmin's own spelling for product families that are not just title case.
_FAMILIES = {
    "fr": "Forerunner",
    "fenix": "fēnix",
    "vivoactive": "vívoactive",
    "vivosmart": "vívosmart",
    "vivomove": "vívomove",
    "vivofit": "vívofit",
    "epix": "epix",
    "quatix": "quatix",
    "tactix": "tactix",
    "marq": "MARQ",
    "hrm": "HRM",
    "gpsmap": "GPSMAP",
}
_WORDS = {"xl": "XL", "lte": "LTE", "amoled": "AMOLED", "gen2": "(Gen 2)", "mtb": "MTB"}
_UNKNOWN = {"manufacturer": None, "product_id": None, "product": None, "display_name": None}


class _FileIdRead(Exception):
    """Raised from the decoder's listener to stop after the file_id message."""


def product_display_name(product: str) -> str:
    """Turn a FIT SDK product key into a readable model name: fr245 → Forerunner 245."""
    words = []
    for token in product.split("_"):
        if token in _WORDS:
            words.append(_WORDS[token])
            continue
        match = re.fullmatch(r"([a-z]+)(\d+[a-z]?)?", token)
        if not match:
            words.append(token)
            continue
        family, number = match.groups()
        words.append(_FAMILIES.get(family, family.capitalize()))
        if number:
            words.append(number.upper() if number[-1].isalpha() else number)
    return " ".join(words)


def _manufacturer_name(manufacturer: Any) -> str | None:
    if not isinstance(manufacturer, str):
        return None
    if manufacturer == "garmin":
        return "Garmin"
    return manufacturer.replace("_", " ").title()


def read_file_id(fit_bytes: bytes) -> dict[str, Any]:
    """Decode only the file_id message of a FIT file."""
    found: dict[str, Any] = {}

    def listener(mesg_num: int, message: dict[str, Any]) -> None:
        if mesg_num == FILE_ID:
            found.update(message)
            raise _FileIdRead

    Decoder(Stream.from_byte_array(bytearray(fit_bytes))).read(
        mesg_listener=listener, enable_crc_check=False
    )
    return found


def device_from_download(archive: bytes) -> dict[str, Any]:
    """Return the recording device from an activity download (a ZIP holding a FIT file).

    The result has manufacturer, product_id, product (the FIT SDK key, e.g. edge_530)
    and display_name (e.g. "Garmin Edge 530", or just "Zwift" for a non-Garmin app).
    Every value is None when the download holds no FIT file.
    """
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        fit_names = [name for name in zipped.namelist() if name.lower().endswith(".fit")]
        if not fit_names:
            return dict(_UNKNOWN)
        file_id = read_file_id(zipped.read(fit_names[0]))

    manufacturer = _manufacturer_name(file_id.get("manufacturer"))
    product_id = file_id.get("product")
    product = file_id.get("garmin_product")
    if not isinstance(product, str):
        product = None
    if product:
        display_name = f"{manufacturer or 'Garmin'} {product_display_name(product)}"
    else:
        display_name = manufacturer
    return {
        "manufacturer": manufacturer,
        "product_id": product_id if isinstance(product_id, int) else None,
        "product": product,
        "display_name": display_name,
    }
