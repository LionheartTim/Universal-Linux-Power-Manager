"""Conservative, offline-first friendly hardware names for ULPM.

Never infer a particular product from an opaque bus address. Prefer the actual
product string exposed by Linux, then pciutils/pci.ids; finally use a clearly
marked generic device type. Raw hardware identifiers belong in Technical Details.
"""
from __future__ import annotations

import gzip
import re
import shlex
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

PCI_ID_FILES = (
    Path('/usr/share/hwdata/pci.ids'),
    Path('/usr/share/misc/pci.ids'),
    Path('/usr/share/pci.ids'),
    Path('/usr/share/hwdata/pci.ids.gz'),
)
PCI_VENDOR_ALIASES = {
    '1002': 'AMD', '1022': 'AMD', '10de': 'NVIDIA', '8086': 'Intel',
    '10ec': 'Realtek', '1102': 'Creative', '13f6': 'C-Media',
    '1b21': 'ASMedia', '1af4': 'Red Hat', '1d6b': 'Linux Foundation',
    '14e4': 'Broadcom', '168c': 'Qualcomm Atheros', '1b73': 'Fresco Logic',
}
PCI_BDF = re.compile(r'^\d{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$')
CODE_NAME = re.compile(r'^(?:generic(?:_\d+)?|card\d+|U0x[0-9a-f]+0x[0-9a-f]+)$', re.I)


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='replace').strip()[:256]
    except (OSError, ValueError):
        return ''


def _hex_id(path: Path) -> str:
    return _text(path).lower().removeprefix('0x')


def friendly_vendor(raw: str) -> str:
    """Avoid showing long legal company names in the normal UI."""
    for fragment, short in (
        ('advanced micro devices', 'AMD'), ('amd/ati', 'AMD'),
        ('nvidia', 'NVIDIA'), ('intel', 'Intel'),
        ('realtek', 'Realtek'), ('creative', 'Creative'),
        ('asmedia', 'ASMedia'), ('c-media', 'C-Media'),
        ('qualcomm', 'Qualcomm'), ('broadcom', 'Broadcom'),
        ('red hat', 'Red Hat'),
    ):
        if fragment in raw.casefold():
            return short
    return raw.split(' [', 1)[0].removesuffix(', Inc.').removesuffix(' Inc.').strip()


def _useful_product(name: str) -> bool:
    val = name.strip()
    return bool(val) and not re.fullmatch(r'(?:Device|Unknown)(?:\s+(?:0x)?[\da-f]{4,8})?', val, re.I)


def lspci_devices() -> dict[str, tuple[str, str]]:
    """Single read-only pciutils invocation for all PCI functions, if present."""
    if not shutil.which('lspci'):
        return {}
    try:
        result = subprocess.run(['lspci', '-D', '-mm'], check=False,
                                capture_output=True, text=True, timeout=2.5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode:
        return {}
    names = {}
    for line in result.stdout.splitlines()[:2048]:
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        if len(fields) >= 4 and PCI_BDF.fullmatch(fields[0]):
            names[fields[0].lower()] = (fields[2], fields[3])
    return names


@lru_cache(maxsize=4)
def load_pci_ids(source: str) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """Read the distro's optional local PCI name database (never download)."""
    vendors: dict[str, str] = {}
    products: dict[tuple[str, str], str] = {}
    path = Path(source)
    try:
        opener = gzip.open if path.suffix == '.gz' else open
        with opener(path, 'rt', encoding='utf-8', errors='replace') as fh:
            active = ''
            for line in fh:
                if line.startswith('#') or line.startswith('C ') or not line.strip():
                    continue
                if not line.startswith('\t'):
                    match = re.match(r'^([0-9a-fA-F]{4})\s{2,}(.+)$', line)
                    active = match[1].lower() if match else ''
                    if match:
                        vendors[active] = match[2].strip()
                elif active and not line.startswith('\t\t'):
                    match = re.match(r'^\t([0-9a-fA-F]{4})\s{2,}(.+)$', line)
                    if match:
                        products[(active, match[1].lower())] = match[2].strip()
    except OSError:
        return {}, {}
    return vendors, products


def pci_db() -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    for p in PCI_ID_FILES:
        if p.is_file():
            return load_pci_ids(str(p))
    return {}, {}


def _pci_function_kind(class_code: str) -> str:
    code = class_code.removeprefix('0x').lower()
    if code.startswith('0403'):
        return 'audio device'
    if code.startswith('04'):
        return 'audio device'
    if code.startswith('0c03'):
        return 'USB Controller'
    if code.startswith('03'):
        return 'Graphics Controller'
    if code.startswith('02'):
        return 'Network Controller'
    if code.startswith('01'):
        return 'Storage Controller'
    return 'Hardware Device'


def describe_pci(path: Path, lspci: dict[str, tuple[str, str]],
                 database: tuple[dict[str, str], dict[tuple[str, str], str]] | None = None) -> str:
    """Use verified PCI product, else vendor + function class, not bus address."""
    vendor_id = _hex_id(path / 'vendor')
    device_id = _hex_id(path / 'device')
    cls = _text(path / 'class')
    db_vendors, db_products = database or ({}, {})
    lspci_vendor, lspci_product = lspci.get(path.name.lower(), ('', ''))
    vendor = PCI_VENDOR_ALIASES.get(vendor_id) or friendly_vendor(lspci_vendor or db_vendors.get(vendor_id, ''))
    model = lspci_product if _useful_product(lspci_product) else db_products.get((vendor_id, device_id), '')
    if model and _useful_product(model):
        # Model might already contain the vendor; avoid "Intel Intel ...".
        if not vendor or model.casefold().startswith(vendor.casefold()):
            return model
        return f'{vendor} {model}'
    generic = _pci_function_kind(cls)
    if vendor:
        return f'{vendor} {generic} (model not reported)'
    return f'{generic} (model not reported)'


def find_pci_parent(source: Path) -> Path | None:
    """Resolve a class/sound/cardN link and find its parent PCI function."""
    try:
        resolved = source.resolve(strict=False)
        candidates = (source / 'device', resolved / 'device', resolved)
        for candidate in candidates:
            node = candidate.resolve(strict=False)
            for parent in (node, *node.parents):
                if PCI_BDF.fullmatch(parent.name):
                    return parent
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def plain_audio_name(name: str) -> str:
    """Fallbacks that communicate missing model data without scary raw tokens."""
    value = name.strip()
    if re.fullmatch(r'U0x[0-9a-f]+0x[0-9a-f]+', value, re.I):
        return 'USB audio device (model not reported)'
    if CODE_NAME.fullmatch(value) or not value:
        return 'Audio device (model not reported)'
    if value.casefold() == 'hdmi':
        return 'HDMI audio device (model not reported)'
    if re.fullmatch(r'PCI\s+\S+', value, re.I):
        return 'Audio device (model not reported)'
    return value.replace('_', ' ')
