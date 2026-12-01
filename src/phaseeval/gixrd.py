"""GIXRD profile workflow: import, peak-region analysis and reflection-position comparison.

Supported scope (gixrd-profile.v1), stated so nothing outside it is implied:

- Input is one reduced 1D intensity profile from a fixed-incidence grazing-incidence detector
  scan of a film. The axis is either 2θ in degrees with the X-ray wavelength, or the
  scattering-vector magnitude q in inverse angstroms. The file names the axis in its header (CSV),
  its fields (the Atomscale XRD response shape) or its scan axis and units (PANalytical XRDML).
  PhaseEval never infers the axis, the unit or the geometry from a file name or from the values.
- 2D detector images and profiles reduced from them belong to the GIWAXS workflow
  (phaseeval.giwaxs). X-ray reflectivity is a different analysis and is refused.
- q is |q| = 4π sin(θ)/λ from the supplied 2θ and λ. For a Cu Kα1/Kα2 source λ is Kα1, and
  the Kα2 component of each reflection is compared at its own position. PhaseEval applies no
  refraction, footprint, absorption or incidence-angle correction and does not strip Kα2. It
  records whether the source says it applied a correction. q is not split into components.
- The analysis subtracts a user-chosen background inside a user-chosen q region, detects peaks
  with scipy.signal.find_peaks, applies the width and separation limits in q coordinates, and
  compares peak positions with reflection positions supplied for candidate film phases and
  substrate features, within a user-set q tolerance.
- A position match supports a hypothesis. It does not identify a phase. Supplied reference
  positions are a selection, and film texture can suppress reflections, so a reference position
  without a peak does not refute a candidate. There is no intensity ranking, phase fraction,
  texture, strain, thickness or crystallite-size output.

The same functions serve the expert's page and an agent's API calls (workbench.gixrd_review).
Default settings are software starting values, not validated scientific thresholds.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import deque
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

ANALYZER = 'phaseeval.gixrd'
ANALYZER_VERSION = '3'
MAX_POINTS = 100_000
MIN_POINTS = 16
MIN_REGION_POINTS = 8
MAX_FILE_BYTES = 8_000_000
# Technical input bounds, not scientific validity limits.
WAVELENGTH_BOUNDS_A = (0.05, 5.0)
SUPPORTED_DEGREE_UNITS = frozenset({'deg', 'degree', 'degrees'})
SCOPE = (
    'Supported input is one 1D profile reduced from a fixed-incidence grazing-incidence detector scan. Missing scan geometry leaves applicability unconfirmed. 2D images and GIWAXS profiles use the GIWAXS workflow. Reflectivity is not supported.',
    'q is the scattering-vector magnitude 4π sin(θ)/λ from the supplied 2θ and wavelength (Kα1 for a Kα1/Kα2 source). No refraction, footprint, absorption or incidence-angle correction is applied, and Kα2 is not stripped.',
    'A position match within the tolerance supports a hypothesis only. It does not identify a phase.',
    'Reference positions are a supplied selection, not every possible reflection. Film texture can suppress reflections. A reference position without a detected peak does not refute a candidate.',
    'When a reference carries calculated powder intensities, its strong lines are tested for absence: no signal above the detection limit at the position. Absent strong lines weigh against a candidate. They do not exclude a strongly textured film.',
    'Coverage is the share of the analyzed region within the match tolerance of any reference position. At high coverage a position match is weak evidence.',
    'Calculated intensities only choose which lines count as strong. No measured intensity ratio, phase fraction, texture, strain, thickness or crystallite size is computed.',
    'Default settings are software starting values, not validated scientific thresholds.',
)

Text = Annotated[str, Field(min_length=1, max_length=300)]
LongText = Annotated[str, Field(min_length=1, max_length=4000)]
PhaseID = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')]
Finite = Annotated[float, Field(allow_inf_nan=False)]
Sha256 = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
FileName = Annotated[str, Field(pattern=r'^[^/\\\x00-\x1f]{1,200}$')]
Wavelength = Annotated[float, Field(ge=WAVELENGTH_BOUNDS_A[0], le=WAVELENGTH_BOUNDS_A[1], allow_inf_nan=False)]
Format = Literal['csv', 'atomscale_xrd_json', 'panalytical_xrdml']


def _none(value) -> bool:
    return value is None


def _empty(value) -> bool:
    return not value


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


def canonical(model: BaseModel) -> bytes:
    """The serialization every GIXRD digest is taken over (the workbench's canonical form)."""
    return (json.dumps(model.model_dump(mode='json'), sort_keys=True, separators=(',', ':'),
                       allow_nan=False) + '\n').encode()


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# Measurement context
# ---------------------------------------------------------------------------

class Specimen(Model):
    label: Text  # what the sample is and who says so, for example "ZnO film on glass (depositor label)"
    source: Text  # where the measurement came from
    synthetic: bool = False  # True only for generated software examples


class Geometry(Model):
    mode: Literal['fixed_incidence_detector_scan'] | None = None
    incidence_angle_deg: Annotated[float, Field(gt=0, lt=90, allow_inf_nan=False)] | None = None
    # What the data source reports about refraction correction. PhaseEval applies none.
    source_refraction_correction: Literal['not_applied', 'applied_by_source', 'not_stated']


class Substrate(Model):
    material: Text | None = None
    orientation: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    notes: LongText | None = None


class Reflection(Model):
    d_angstrom: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)]
    hkl: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    # Calculated powder intensity, in percent of the strongest calculated line of this reference.
    # Serialized only when present, so earlier references keep their bytes and digests.
    relative_intensity: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)] | None = Field(default=None, exclude_if=_none)


class ReferenceGeneration(Model):
    """How calculated reference positions were produced, so they can be regenerated and checked."""
    method: LongText
    structure_file: FileName
    structure_sha256: Sha256
    structure_source: Text
    structure_attribution: Text
    structure_license: Text
    tool: Text
    tool_version: Annotated[str, Field(min_length=1, max_length=64)]
    wavelength_angstrom: Wavelength
    limitation: LongText


class ReferencePhase(Model):
    id: PhaseID
    name: Text
    role: Literal['film_candidate', 'substrate']
    source: Text  # where these positions came from: database entry, CIF, publication
    reflections: tuple[Reflection, ...] = Field(min_length=1, max_length=500)
    generation: ReferenceGeneration | None = Field(default=None, exclude_if=_none)


class References(Model):
    schema_version: Literal['gixrd-references.v1'] = 'gixrd-references.v1'
    phases: tuple[ReferencePhase, ...] = Field(min_length=1, max_length=50)

    @model_validator(mode='after')
    def unique(self):
        if len({p.id for p in self.phases}) != len(self.phases):
            raise ValueError('Each reference phase id appears once')
        return self


class OriginalFile(Model):
    name: FileName
    format: Format
    sha256: Sha256
    size_bytes: int = Field(ge=1, le=MAX_FILE_BYTES)


class SourceFile(Model):
    """A companion file kept byte for byte beside the measurement: a native export, the
    depositor's description or a reference structure. Never an expert label."""
    name: FileName
    role: Literal['native_export', 'depositor_description', 'reference_structure']
    sha256: Sha256
    size_bytes: int = Field(ge=1, le=MAX_FILE_BYTES)
    note: Text | None = Field(default=None, exclude_if=_none)


class PublicSource(Model):
    """Where public data came from and the terms it is reused under."""
    url: Text
    doi: Text
    version: Text
    license: Text
    attribution: Text
    archive: FileName
    archive_sha256: Sha256
    archive_member: Text
    publication: Text
    context: LongText  # what the depositor says about the specimen; context, not ground truth
    intended_use: LongText


class Spectrum(Model):
    """The X-ray lines the source file states. Counts hold the combined signal."""
    kalpha1_angstrom: Wavelength
    kalpha2_angstrom: Wavelength
    kalpha2_to_kalpha1_ratio: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)] | None


class Profile(Model):
    """The parsed arrays, exactly as read. Stored once as its own blob."""
    schema_version: Literal['gixrd-profile.v1'] = 'gixrd-profile.v1'
    axis: Literal['two_theta_deg', 'q_inv_angstrom']
    x: tuple[Finite, ...]
    intensity: tuple[Finite, ...]


class Measurement(Model):
    schema_version: Literal['gixrd-measurement.v1'] = 'gixrd-measurement.v1'
    specimen: Specimen
    question: LongText
    geometry: Geometry | None = None
    axis: Literal['two_theta_deg', 'q_inv_angstrom']
    wavelength_angstrom: Wavelength | None  # the wavelength q is computed with (Kα1 for a Kα1/Kα2 source)
    instrument: Text | None = None
    substrate: Substrate
    original: OriginalFile
    profile_sha256: Sha256
    references_sha256: Sha256
    points: int = Field(ge=MIN_POINTS, le=MAX_POINTS)
    x_range: tuple[Finite, Finite]
    intensity_min: Finite
    source_ids: dict[str, Annotated[str, Field(max_length=200)]] = Field(default_factory=dict)
    source_reported_peaks: bool = False  # the source file lists its own peaks; retained, not used
    not_supplied: tuple[str, ...]
    imported_by: Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    # Serialized only when present, so earlier records keep their bytes and digests.
    spectrum: Spectrum | None = Field(default=None, exclude_if=_none)
    intensity_unit: Literal['counts'] | None = Field(default=None, exclude_if=_none)
    conversion: LongText | None = Field(default=None, exclude_if=_none)
    source_metadata: dict[str, Annotated[str, Field(max_length=2000)]] = Field(default_factory=dict, exclude_if=_empty)
    public_source: PublicSource | None = Field(default=None, exclude_if=_none)
    attachments: tuple[SourceFile, ...] = Field(default=(), exclude_if=_empty)

    @model_validator(mode='after')
    def consistent(self):
        if self.axis == 'two_theta_deg' and self.wavelength_angstrom is None:
            raise ValueError('A 2θ profile needs its X-ray wavelength in angstroms')
        if self.spectrum is not None and (self.axis != 'two_theta_deg' or self.spectrum.kalpha1_angstrom != self.wavelength_angstrom):
            raise ValueError('A stated Kα1/Kα2 spectrum belongs to a 2θ profile whose wavelength is Kα1')
        return self


class ImportRequest(Model):
    """What a scientist or an agent supplies. Every field the analysis depends on is explicit."""
    filename: FileName
    format: Format
    content: Annotated[str, Field(min_length=1, max_length=MAX_FILE_BYTES)]
    specimen: Specimen
    question: LongText
    geometry: Geometry | None = None
    wavelength_angstrom: Wavelength | None = None
    instrument: Text | None = None
    substrate: Substrate = Substrate()
    references: References
    public_source: PublicSource | None = Field(default=None, exclude_if=_none)


def _values(rows, name):
    out = []
    for row, value in rows:
        if isinstance(value, bool):
            raise ValueError(f'{name} at {row} is a Boolean, not a number')
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f'{name} at {row} is not a number: {str(value)[:40]!r}') from None
        if not math.isfinite(number):
            raise ValueError(f'{name} at {row} is not finite')
        out.append(number)
    return out


def _parsed(axis, xs, ys, **extra):
    return {'axis': axis, 'x': xs, 'y': ys, 'ids': {}, 'reported': False, 'wavelength': None,
            'omega': None, 'spectrum': None, 'unit': None, 'metadata': {}, 'conversion': None} | extra


def _parse_csv(text: str):
    """Comment lines start with '#'. The first other line is the header: an axis column named
    two_theta_deg or q_inv_angstrom, then intensity. No other columns, no reordering."""
    lines = [(i, line) for i, line in enumerate(text.splitlines(), 1) if line.strip() and not line.lstrip().startswith('#')]
    if not lines:
        raise ValueError('The CSV file holds no header or data')
    (head_line, head), body = lines[0], lines[1:]
    header = [h.strip() for h in next(csv.reader([head]))]
    if len(header) != 2 or header[0] not in ('two_theta_deg', 'q_inv_angstrom') or header[1] != 'intensity':
        raise ValueError(f'Line {head_line}: the header must be "two_theta_deg,intensity" or "q_inv_angstrom,intensity". '
                         'The column name states the axis and its unit.')
    xs, ys = [], []
    for line_no, line in body:
        fields = next(csv.reader([line]))
        if len(fields) != 2:
            raise ValueError(f'Line {line_no}: expected 2 values, found {len(fields)}')
        xs.append((f'line {line_no}', fields[0].strip()))
        ys.append((f'line {line_no}', fields[1].strip()))
    return _parsed(header[0], _values(xs, header[0]), _values(ys, 'intensity'))


def _parse_atomscale(text: str):
    """The Atomscale XRD response shape (docs.atomscale.ai, spectroscopy/xrd): two_theta,
    two_theta_unit, intensities, wavelength_angstrom, and identifiers. It carries no geometry."""
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f'The JSON file does not parse: {exc.msg} at line {exc.lineno}') from None
    if not isinstance(value, dict):
        raise ValueError('The JSON file must hold one XRD object')
    for key in ('two_theta', 'intensities', 'two_theta_unit'):
        if key not in value:
            raise ValueError(f'The XRD object has no "{key}" field')
    unit = value['two_theta_unit']
    if not isinstance(unit, str) or unit.strip().lower() not in SUPPORTED_DEGREE_UNITS:
        raise ValueError(f'two_theta_unit {str(unit)[:20]!r} is not supported. Supply 2θ in degrees.')
    if not isinstance(value['two_theta'], list) or not isinstance(value['intensities'], list):
        raise ValueError('two_theta and intensities must be lists of numbers')
    xs = _values([(f'two_theta[{i}]', v) for i, v in enumerate(value['two_theta'])], '2θ')
    ys = _values([(f'intensities[{i}]', v) for i, v in enumerate(value['intensities'])], 'intensity')
    wavelength = value.get('wavelength_angstrom')
    if wavelength is not None and (isinstance(wavelength, bool) or not isinstance(wavelength, int | float)):
        raise ValueError('wavelength_angstrom must be a number or null')
    ids = {k: str(value[k]) for k in ('data_id', 'id', 'last_updated') if isinstance(value.get(k), str | int) and not isinstance(value.get(k), bool)}
    return _parsed('two_theta_deg', xs, ys, ids=ids, reported=bool(value.get('detected_peaks')),
                   wavelength=None if wavelength is None else float(wavelength))


def _parse_xrdml(text: str):
    """One PANalytical XRDML 2θ scan at a fixed Omega. Narrow on purpose: one measurement, one
    completed scan with scanAxis 2Theta, 2θ start and end positions in degrees, an optional fixed Omega
    in degrees, counts, unit attenuation factors and a stated Kα1 in Å. Anything else is
    refused, never guessed. Namespace handling follows AgentXRD's xrdml reader."""
    import xml.etree.ElementTree as ET
    if '<!DOCTYPE' in text or '<!ENTITY' in text:
        raise ValueError('The XRDML file declares a document type or entities, which PhaseEval does not read')
    try:
        root = ET.fromstring(text.encode('utf-8'))
    except ET.ParseError as exc:
        raise ValueError(f'The XRDML file does not parse: {exc}') from None
    ns = root.tag.split('}', 1)[0] + '}' if root.tag.startswith('{') else ''
    if root.tag != ns + 'xrdMeasurements':
        raise ValueError('The file is not an XRDML measurement document')

    def one(parent, name, what):
        found = parent.findall(ns + name)
        if len(found) != 1:
            raise ValueError(f'The XRDML file holds {len(found)} {what}. PhaseEval reads exactly one.')
        return found[0]

    def number(node, what, unit=None):
        if node is None or node.text is None:
            raise ValueError(f'The XRDML file states no {what}')
        if unit is not None and node.attrib.get('unit') != unit:
            raise ValueError(f'The XRDML {what} is in {node.attrib.get("unit")!r}. Supported: {unit!r}.')
        return _values([(what, node.text.strip())], what)[0]

    measurement = one(root, 'xrdMeasurement', 'measurements')
    if measurement.attrib.get('measurementType') != 'Scan':
        raise ValueError(f'The XRDML measurement type is {measurement.attrib.get("measurementType")!r}. Supported: a scan.')
    scan = one(measurement, 'scan', 'scans')
    axis = scan.attrib.get('scanAxis')
    if axis != '2Theta':
        raise ValueError(f'The XRDML scan axis is {axis!r}. Supported: a 2Theta scan at fixed Omega. '
                         'Reflectivity and coupled scans are not GIXRD profiles.')
    if scan.attrib.get('status') != 'Completed':
        raise ValueError(f'The XRDML scan status is {scan.attrib.get("status")!r}. Supported: Completed.')
    points = one(scan, 'dataPoints', 'data point blocks')
    positions = {}
    for node in points.findall(ns + 'positions'):
        name = node.attrib.get('axis')
        if name in positions:
            raise ValueError(f'The XRDML file lists the {name} axis twice')
        positions[name] = node
    two_theta, omega = positions.get('2Theta'), positions.get('Omega')
    if two_theta is None:
        raise ValueError('The XRDML file must state 2Theta positions')
    if two_theta.find(ns + 'listPositions') is not None or two_theta.find(ns + 'commonPosition') is not None:
        raise ValueError('The XRDML 2Theta positions must be a start and end position')
    for name, node in positions.items():
        if name != '2Theta' and node.find(ns + 'commonPosition') is None:
            raise ValueError(f'The XRDML {name} axis moves during the scan. Supported: a fixed {name}.')
    start = number(two_theta.find(ns + 'startPosition'), '2Theta start position')
    end = number(two_theta.find(ns + 'endPosition'), '2Theta end position')
    if two_theta.attrib.get('unit') != 'deg':
        raise ValueError(f'The XRDML 2Theta unit is {two_theta.attrib.get("unit")!r}. Supported: deg.')
    incidence = number(omega.find(ns + 'commonPosition'), 'Omega position') if omega is not None else None
    if omega is not None and omega.attrib.get('unit') != 'deg':
        raise ValueError(f'The XRDML Omega unit is {omega.attrib.get("unit")!r}. Supported: deg.')
    counts = points.findall(ns + 'intensities') + points.findall(ns + 'counts')
    if len(counts) != 1 or counts[0].attrib.get('unit') != 'counts':
        raise ValueError('The XRDML file must hold one intensities array in counts')
    tokens = (counts[0].text or '').split()
    ys = _values([(f'intensities[{i}]', v) for i, v in enumerate(tokens)], 'intensity')
    if len(ys) < 2 or end <= start:
        raise ValueError('The XRDML 2Theta scan must run from a lower to a higher angle over at least 2 points')
    factors = points.find(ns + 'beamAttenuationFactors')
    if factors is not None:
        values = _values([(f'beamAttenuationFactors[{i}]', v) for i, v in enumerate((factors.text or '').split())], 'attenuation factor')
        if len(values) != len(ys) or any(v != 1.0 for v in values):
            raise ValueError('The XRDML beam attenuation factors are not all 1. PhaseEval does not rescale counts.')
    lines = measurement.find(ns + 'usedWavelength')
    if lines is None:
        raise ValueError('The XRDML file states no wavelength')
    k1 = number(lines.find(ns + 'kAlpha1'), 'Kα1 wavelength', 'Angstrom')
    spectrum = None
    if lines.find(ns + 'kAlpha2') is not None:
        ratio = lines.find(ns + 'ratioKAlpha2KAlpha1')
        spectrum = Spectrum(kalpha1_angstrom=k1, kalpha2_angstrom=number(lines.find(ns + 'kAlpha2'), 'Kα2 wavelength', 'Angstrom'),
                            kalpha2_to_kalpha1_ratio=None if ratio is None else number(ratio, 'Kα2/Kα1 ratio'))
    xs = [float(v) for v in np.linspace(start, end, len(ys))]

    def text_of(path):
        node = root.find(path)
        return node.text.strip() if node is not None and node.text and node.text.strip() else None

    detector = root.find(f'.//{ns}detector')
    metadata = {'scan mode': scan.attrib.get('mode'), 'intended wavelength': lines.attrib.get('intended'),
                'counting time (s)': text_of(f'.//{ns}dataPoints/{ns}commonCountingTime'),
                'start time': text_of(f'.//{ns}header/{ns}startTimeStamp'), 'end time': text_of(f'.//{ns}header/{ns}endTimeStamp'),
                'anode': text_of(f'.//{ns}xRayTube/{ns}anodeMaterial'), 'detector': detector.attrib.get('name') if detector is not None else None,
                'x-ray tube': (root.find(f'.//{ns}xRayTube').attrib.get('name') if root.find(f'.//{ns}xRayTube') is not None else None),
                'comments': ' | '.join(e.text.strip() for e in root.findall(f'{ns}comment/{ns}entry') if e.text and e.text.strip()) or None,
                'sample offsets': ' | '.join(f'{p.attrib.get("axis")} {p.text.strip()} {p.attrib.get("unit")}' for p in measurement.findall(f'{ns}sampleOffset/{ns}position') if p.text) or None,
                'other fixed axes': ' | '.join(f'{k} {(v.find(ns + "commonPosition").text or "").strip()} {v.attrib.get("unit")}' for k, v in positions.items() if k not in ('2Theta', 'Omega')) or None}
    return _parsed('two_theta_deg', xs, ys, wavelength=k1, omega=incidence, spectrum=spectrum, unit='counts',
                   metadata={k: v for k, v in metadata.items() if v},
                   conversion=f'2θ positions are {len(ys)} equally spaced values from startPosition {start:g}° to endPosition {end:g}°, '
                              'the XRDML convention. Counts are read unchanged. Calibration offsets and sample offsets in the file are recorded, not applied.')


PARSERS = {'csv': _parse_csv, 'atomscale_xrd_json': _parse_atomscale, 'panalytical_xrdml': _parse_xrdml}


def parse(request: ImportRequest, imported_by: str) -> tuple[Measurement, Profile, bytes, bytes]:
    """Validate and parse an import. Returns the measurement record, the parsed profile and the
    exact original bytes and canonical reference bytes to store. Raises ValueError with a
    message a scientist can act on."""
    raw = request.content.encode('utf-8')
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f'The file is larger than {MAX_FILE_BYTES // 1_000_000} MB')
    found = PARSERS[request.format](request.content)
    xs, ys, axis = found['x'], found['y'], found['axis']
    wavelength = request.wavelength_angstrom
    if found['wavelength'] is not None:
        if wavelength is not None and not math.isclose(wavelength, found['wavelength'], rel_tol=0, abs_tol=1e-6):
            raise ValueError(f'The file states wavelength {found["wavelength"]} Å and the form states {wavelength} Å. Correct one.')
        wavelength = found['wavelength']
        if not WAVELENGTH_BOUNDS_A[0] <= wavelength <= WAVELENGTH_BOUNDS_A[1]:
            raise ValueError(f'The file wavelength {wavelength} Å is outside the supported {WAVELENGTH_BOUNDS_A[0]} to {WAVELENGTH_BOUNDS_A[1]} Å')
    geometry = request.geometry
    if found['omega'] is not None:
        if geometry is not None and geometry.incidence_angle_deg is not None and not math.isclose(
                geometry.incidence_angle_deg, found['omega'], rel_tol=0, abs_tol=1e-9):
            raise ValueError(f'The file states a fixed Omega of {found["omega"]:g}° and the form states an incidence angle of '
                             f'{geometry.incidence_angle_deg:g}°. Correct the form.')
        geometry = Geometry(mode='fixed_incidence_detector_scan',
                            incidence_angle_deg=geometry.incidence_angle_deg if geometry and geometry.incidence_angle_deg is not None else found['omega'],
                            source_refraction_correction=geometry.source_refraction_correction if geometry else 'not_stated')
    if len(xs) != len(ys):
        raise ValueError(f'The axis has {len(xs)} values and intensity has {len(ys)}')
    if not MIN_POINTS <= len(xs) <= MAX_POINTS:
        raise ValueError(f'The profile has {len(xs)} points. Supported: {MIN_POINTS} to {MAX_POINTS}.')
    steps = np.diff(np.asarray(xs))
    if (steps <= 0).any():
        at = int(np.argmax(steps <= 0)) + 1
        raise ValueError(f'The axis must increase at every point. Point {at + 1} repeats or decreases. '
                         'Sort and remove duplicates at the source. PhaseEval does not reorder data.')
    if axis == 'two_theta_deg':
        if wavelength is None:
            raise ValueError('A 2θ profile needs its X-ray wavelength in angstroms')
        if xs[0] <= 0 or xs[-1] >= 180:
            raise ValueError('2θ values must be between 0 and 180 degrees')
    elif xs[0] <= 0:
        raise ValueError('q values must be greater than 0 Å⁻¹')
    profile = Profile(axis=axis, x=tuple(xs), intensity=tuple(ys))
    references = canonical(request.references)
    not_supplied = tuple(name for name, present in (
        ('wavelength', wavelength is not None), ('instrument', request.instrument is not None),
        ('substrate material', request.substrate.material is not None),
        ('substrate orientation', request.substrate.orientation is not None),
        ('refraction correction status', geometry is not None and geometry.source_refraction_correction != 'not_stated'),
        ('scan geometry', geometry is not None and geometry.mode is not None),
        ('incidence angle', geometry is not None and geometry.incidence_angle_deg is not None),
        *((('intensity uncertainty', False),) if request.format == 'panalytical_xrdml' else ())) if not present)
    measurement = Measurement(
        specimen=request.specimen, question=request.question, geometry=geometry, axis=axis,
        wavelength_angstrom=wavelength, instrument=request.instrument, substrate=request.substrate,
        original=OriginalFile(name=request.filename, format=request.format, sha256=sha256(raw), size_bytes=len(raw)),
        profile_sha256=sha256(canonical(profile)), references_sha256=sha256(references), points=len(xs),
        x_range=(xs[0], xs[-1]), intensity_min=min(ys), source_ids=found['ids'], source_reported_peaks=found['reported'],
        not_supplied=not_supplied, imported_by=imported_by, spectrum=found['spectrum'], intensity_unit=found['unit'],
        conversion=found['conversion'], source_metadata=found['metadata'], public_source=request.public_source)
    return measurement, profile, raw, references


def reparse(measurement: Measurement, original: bytes, references: bytes) -> Profile:
    """The profile the original bytes give under the recorded import, for custody checks.
    Companion attachments are bound by their own hashes, not by the parse."""
    request = ImportRequest(
        filename=measurement.original.name, format=measurement.original.format, content=original.decode('utf-8'),
        specimen=measurement.specimen, question=measurement.question, geometry=measurement.geometry,
        wavelength_angstrom=measurement.wavelength_angstrom, instrument=measurement.instrument,
        substrate=measurement.substrate, references=References.model_validate_json(references),
        public_source=measurement.public_source)
    found, profile, _, _ = parse(request, measurement.imported_by)
    if found != measurement.model_copy(update={'attachments': ()}):
        raise ValueError('The stored measurement differs from its original file')
    return profile


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

class Background(Model):
    method: Literal['none', 'polynomial', 'rolling_minimum'] = 'rolling_minimum'
    polynomial_order: int = Field(default=3, ge=0, le=6)
    clip_iterations: int = Field(default=20, ge=0, le=100)  # iterative clipping below the fit
    window_q: Annotated[float, Field(gt=0, le=5, allow_inf_nan=False)] = 0.3  # rolling minimum full window width, Å⁻¹


class PeakDetection(Model):
    min_prominence_fraction: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)] = 0.05  # of the net range in the region
    min_width_q: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] = 0.005  # Å⁻¹, width at half prominence
    min_separation_q: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] = 0.02  # Å⁻¹, between peak positions


class AbsenceTest(Model):
    """Which reference lines count as strong, and when one of them counts as absent. Applies only to
    references that carry calculated intensities. Software starting values, not validated thresholds."""
    min_relative_intensity: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)] = 20.0  # percent of the reference's strongest line
    detection_sigma: Annotated[float, Field(gt=0, le=20, allow_inf_nan=False)] = 3.0  # excess over the local level, in standard errors


class Settings(Model):
    schema_version: Literal['gixrd-settings.v1'] = 'gixrd-settings.v1'
    q_min: Annotated[float, Field(gt=0, allow_inf_nan=False)]  # analysis region, Å⁻¹
    q_max: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    background: Background = Background()
    peaks: PeakDetection = PeakDetection()
    match_tolerance_q: Annotated[float, Field(gt=0, le=0.5, allow_inf_nan=False)] = 0.02  # Å⁻¹
    # None: no absent-line test, as in every attempt stored before it existed. Serialized only when
    # set, so those attempts keep their bytes and digests.
    absence: AbsenceTest | None = Field(default=None, exclude_if=_none)

    @model_validator(mode='after')
    def ordered(self):
        if self.q_max <= self.q_min:
            raise ValueError('q_max must be greater than q_min')
        return self


class Explanation(Model):
    """A reference position within the match tolerance of a peak. Δq = peak q − reference q.
    line says which X-ray line the position is computed for."""
    phase: str
    role: Literal['film_candidate', 'substrate']
    hkl: str | None
    d_angstrom: float
    delta_q: float
    line: Literal['kalpha1', 'kalpha2'] = 'kalpha1'


class Peak(Model):
    index: int  # 1-based, in order of q
    q: float
    d_angstrom: float
    two_theta_deg: float | None
    net_height: float
    prominence: float
    fwhm_q: float  # width at half prominence (scipy peak_widths, rel_height 0.5), in q
    explained_by: tuple[Explanation, ...]
    status: Literal['unexplained', 'one_reference', 'several_references']


class ReflectionComparison(Model):
    hkl: str | None
    d_angstrom: float
    q: float  # the Kα1 (or single-wavelength) position
    in_region: bool  # inside the measured points of the analyzed region
    peak: int | None  # the nearest peak within tolerance of q, else None
    delta_q: float | None
    q_kalpha2: float | None = None  # the Kα2 position in the same Kα1-derived q axis
    # The absent-line test, only for a strong line inside the region (Settings.absence).
    relative_intensity: float | None = Field(default=None, exclude_if=_none)
    strong: Literal['matched', 'absent', 'not_assessable'] | None = Field(default=None, exclude_if=_none)
    excess_sigma: float | None = Field(default=None, exclude_if=_none)  # local excess over the surrounding level, in standard errors


class StrongLines(Model):
    """Strong calculated lines of one reference inside the analyzed region."""
    in_region: int
    matched: int  # a detected peak within the match tolerance
    absent: int  # no peak, and no signal above the detection limit at the position
    not_assessable: int  # no peak, but signal above the limit, or too few points to test


class PhaseComparison(Model):
    id: str
    name: str
    role: Literal['film_candidate', 'substrate']
    in_region: int
    matched: int  # positions in the region with a peak within tolerance
    outside_region: int
    reflections: tuple[ReflectionComparison, ...]
    coverage: float | None = Field(default=None, exclude_if=_none)  # share of the region within tolerance of this reference's positions
    strong: StrongLines | None = Field(default=None, exclude_if=_none)  # None: no calculated intensities, or the test is off


class Result(Model):
    schema_version: Literal['gixrd-result.v1'] = 'gixrd-result.v1'
    measurement_sha256: Sha256
    settings_sha256: Sha256
    references_sha256: Sha256
    tool: dict[str, str]
    resolved: dict  # every derived parameter the computation used
    peaks: tuple[Peak, ...]
    phases: tuple[PhaseComparison, ...]
    unexplained_peaks: tuple[int, ...]
    curve: dict[str, tuple[float, ...]]  # q, intensity, background, net inside the region
    limits: tuple[str, ...]
    # Share of the analyzed region within the match tolerance of any reference position: how often a
    # peak anywhere would match by chance. Serialized only when computed (analyzer version 3 on).
    coverage: float | None = Field(default=None, exclude_if=_none)


_SOURCE = Path(__file__)
_IDENTITY: dict[str, str] = {}


def tool_identity() -> dict[str, str]:
    """The code that computed a result: this module's source hash and commit, and the numerical
    library versions. A changed analysis gives a changed identity."""
    if not _IDENTITY:
        from phaseeval.source_version import git_output

        def of(name):
            try:
                return version(name)
            except PackageNotFoundError:
                return 'unknown'
        root = _SOURCE.parents[2]
        _IDENTITY.update({'name': ANALYZER, 'version': ANALYZER_VERSION, 'source_file': 'src/phaseeval/gixrd.py',
                          'source_sha256': sha256(_SOURCE.read_bytes()),
                          'source_commit': git_output(root, 'rev-parse', 'HEAD') or 'unavailable',
                          'numpy': np.__version__, 'scipy': of('scipy')})
    return dict(_IDENTITY)


def q_axis(profile: Profile, wavelength: float | None) -> np.ndarray:
    x = np.asarray(profile.x, dtype=float)
    if profile.axis == 'q_inv_angstrom':
        return x
    if wavelength is None:
        raise ValueError('Converting 2θ to q needs the X-ray wavelength in angstroms')
    return 4 * np.pi * np.sin(np.radians(x) / 2) / wavelength


def two_theta(q: float, wavelength: float | None) -> float | None:
    if wavelength is None:
        return None
    s = q * wavelength / (4 * np.pi)
    return float(np.degrees(2 * np.arcsin(s))) if 0 < s <= 1 else None


def default_settings(measurement: Measurement, profile: Profile) -> Settings:
    q = q_axis(profile, measurement.wavelength_angstrom)
    return Settings(q_min=float(q[0]), q_max=float(q[-1]), absence=AbsenceTest())


def _coverage(positions, tolerance: float, lo: float, hi: float) -> float:
    """Share of [lo, hi] within ±tolerance of any position: the union of the windows, clipped to the region."""
    covered, end = 0.0, lo
    for q in sorted(positions):
        a, b = max(q - tolerance, end), min(q + tolerance, hi)
        if b > a:
            covered += b - a
            end = b
    return covered / (hi - lo) if hi > lo else 0.0


def _excess(q, y, q_ref: float, tolerance: float) -> float | None:
    """How far the mean intensity within ±tolerance of q_ref stands above the level around it, in
    standard errors. The level is the median of the points between 1.5 and 5 tolerances away, so one
    neighboring peak does not set it. The noise is 1.4826 × MAD of the first differences / √2 over the
    same ±5 tolerances, which a peak barely moves. None when there are too few points to test."""
    core = np.abs(q - q_ref) <= tolerance
    near = np.abs(q - q_ref) <= 5 * tolerance
    ring = near & (np.abs(q - q_ref) >= 1.5 * tolerance)
    if core.sum() < 2 or ring.sum() < 6:
        return None
    steps = np.diff(y[near])
    noise = 1.4826 * float(np.median(np.abs(steps - np.median(steps)))) / math.sqrt(2)
    if noise <= 0:
        return None
    return float((y[core].mean() - np.median(y[ring])) / (noise / math.sqrt(int(core.sum()))))


def _windows(q, width):
    """Index bounds [lo, hi) of every point within ±width/2 of each point, in q coordinates."""
    return np.searchsorted(q, q - width / 2, 'left'), np.searchsorted(q, q + width / 2, 'right')


def _background(q, y, settings: Background):
    if settings.method == 'none':
        return np.zeros_like(y), {}
    if settings.method == 'polynomial':
        t = (q - q[0]) / (q[-1] - q[0]) * 2 - 1
        fit = y
        for _ in range(settings.clip_iterations + 1):
            coefficients = np.polynomial.polynomial.polyfit(t, fit, settings.polynomial_order)
            line = np.polynomial.polynomial.polyval(t, coefficients)
            fit = np.minimum(y, line)
        return line, {'background_coefficients_normalized_q': [float(c) for c in coefficients]}
    if settings.window_q > q[-1] - q[0]:
        raise ValueError(f'The rolling minimum window ({settings.window_q} Å⁻¹) is wider than the region ({q[-1] - q[0]:.4g} Å⁻¹)')
    lo, hi = _windows(q, settings.window_q)
    minimum, window = np.empty_like(y), deque()
    right = 0
    for i in range(len(y)):  # sliding minimum over windows whose bounds only move forward
        while right < hi[i]:
            while window and y[window[-1]] >= y[right]:
                window.pop()
            window.append(right)
            right += 1
        while window[0] < lo[i]:
            window.popleft()
        minimum[i] = y[window[0]]
    total = np.concatenate([[0.0], np.cumsum(minimum)])
    line = (total[hi] - total[lo]) / (hi - lo)
    counts = hi - lo
    return line, {'background_window': f'centered window of ±{settings.window_q / 2:g} Å⁻¹ in q: minimum, then mean of those minima',
                  'background_window_points_min': int(counts.min()), 'background_window_points_max': int(counts.max())}


def analyze(measurement: Measurement, profile: Profile, references: References, settings: Settings,
            measurement_sha256: str) -> Result:
    """One deterministic analysis. The result names the exact inputs and every resolved value."""
    from scipy.signal import find_peaks, peak_widths
    if profile.axis != measurement.axis or sha256(canonical(profile)) != measurement.profile_sha256:
        raise ValueError('The profile is not the one this measurement recorded')
    q_all = q_axis(profile, measurement.wavelength_angstrom)
    y_all = np.asarray(profile.intensity, dtype=float)
    inside = (q_all >= settings.q_min) & (q_all <= settings.q_max)
    count = int(inside.sum())
    if count < MIN_REGION_POINTS:
        raise ValueError(f'The region {settings.q_min:g} to {settings.q_max:g} Å⁻¹ holds {count} points. '
                         f'Choose a region with at least {MIN_REGION_POINTS} points inside the measured {float(q_all[0])!r} to {float(q_all[-1])!r} Å⁻¹.')
    q, y = q_all[inside], y_all[inside]
    observed = (float(q[0]), float(q[-1]))  # the analyzed support; nothing outside it counts as inspected
    steps = np.diff(q)
    background, extra = _background(q, y, settings.background)
    net = y - background
    span = float(net.max() - net.min())
    threshold = settings.peaks.min_prominence_fraction * span
    index = np.arange(len(q), dtype=float)
    candidates = np.array([], dtype=int)
    if span > 0:
        candidates, props = find_peaks(net, prominence=threshold)
    rows = []
    if len(candidates):
        widths = peak_widths(net, candidates, rel_height=0.5, prominence_data=(props['prominences'], props['left_bases'], props['right_bases']))
        left, right = np.interp(widths[2], index, q), np.interp(widths[3], index, q)
        for n, i in enumerate(candidates):
            delta = 0.0
            if 0 < i < len(net) - 1:
                a, b, c = net[i - 1], net[i], net[i + 1]
                denominator = a - 2 * b + c
                delta = float(np.clip(0.5 * (a - c) / denominator, -0.5, 0.5)) if denominator else 0.0
            rows.append({'q': float(np.interp(i + delta, index, q)), 'height': float(net[i]),
                         'prominence': float(props['prominences'][n]), 'width': float(right[n] - left[n])})
    wide = [r for r in rows if r['width'] >= settings.peaks.min_width_q]
    kept = []
    for row in sorted(wide, key=lambda r: -r['prominence']):  # the more prominent of two close peaks stays
        if all(abs(row['q'] - k['q']) >= settings.peaks.min_separation_q for k in kept):
            kept.append(row)
    kept.sort(key=lambda r: r['q'])
    positions = [r['q'] for r in kept]

    spectrum = measurement.spectrum
    scale = spectrum.kalpha2_angstrom / spectrum.kalpha1_angstrom if spectrum else None
    tolerance = settings.match_tolerance_q
    explained = [[] for _ in kept]

    def nearest(target):
        if not positions:
            return None, None
        n = int(np.argmin([abs(p - target) for p in positions]))
        delta = positions[n] - target
        return (n, delta) if abs(delta) <= tolerance else (None, None)

    phases = []
    test = settings.absence
    for phase in references.phases:
        compared, matched, outside = [], 0, 0
        tested = test is not None and any(r.relative_intensity is not None for r in phase.reflections)
        counts = {'matched': 0, 'absent': 0, 'not_assessable': 0}
        for reflection in phase.reflections:
            q_ref = 2 * math.pi / reflection.d_angstrom
            q_two = q_ref * scale if scale else None
            in_region = observed[0] <= q_ref <= observed[1]
            peak = delta = None
            if not in_region:
                outside += 1
            else:
                peak, delta = nearest(q_ref)
                if peak is not None:
                    matched += 1
                    explained[peak].append(Explanation(phase=phase.id, role=phase.role, hkl=reflection.hkl,
                                                       d_angstrom=reflection.d_angstrom, delta_q=delta))
            if q_two is not None and observed[0] <= q_two <= observed[1]:
                other, other_delta = nearest(q_two)
                if other is not None and other != peak:
                    explained[other].append(Explanation(phase=phase.id, role=phase.role, hkl=reflection.hkl,
                                                        d_angstrom=reflection.d_angstrom, delta_q=other_delta, line='kalpha2'))
            strong = excess = None
            if tested and in_region and (reflection.relative_intensity or 0) >= test.min_relative_intensity:
                if peak is not None:
                    strong = 'matched'
                else:
                    excess = _excess(q, y, q_ref, tolerance)
                    strong = 'absent' if excess is not None and excess < test.detection_sigma else 'not_assessable'
                counts[strong] += 1
            compared.append(ReflectionComparison(hkl=reflection.hkl, d_angstrom=reflection.d_angstrom, q=q_ref,
                                                 in_region=in_region, peak=None if peak is None else peak + 1,
                                                 delta_q=delta, q_kalpha2=q_two, relative_intensity=reflection.relative_intensity,
                                                 strong=strong, excess_sigma=excess))
        phases.append(PhaseComparison(
            id=phase.id, name=phase.name, role=phase.role, in_region=len(compared) - outside, matched=matched, outside_region=outside,
            reflections=tuple(compared), coverage=_coverage([c.q for c in compared if c.in_region], tolerance, *observed),
            strong=StrongLines(in_region=sum(counts.values()), **counts) if tested else None))
    peaks = []
    for n, row in enumerate(kept):
        sources = {e.phase for e in explained[n]}
        peaks.append(Peak(index=n + 1, q=row['q'], d_angstrom=2 * math.pi / row['q'],
                          two_theta_deg=two_theta(row['q'], measurement.wavelength_angstrom),
                          net_height=row['height'], prominence=row['prominence'], fwhm_q=row['width'],
                          explained_by=tuple(explained[n]),
                          status='unexplained' if not sources else 'one_reference' if len(sources) == 1 else 'several_references'))
    resolved = {'region_points': len(q), 'requested_region_q': [settings.q_min, settings.q_max], 'observed_region_q': list(observed),
                'q_spacing_min': float(steps.min()), 'q_spacing_max': float(steps.max()), 'net_range': span,
                'prominence_threshold': threshold, 'candidate_peaks': len(rows),
                'rejected_by_width': len(rows) - len(wide), 'rejected_by_separation': len(wide) - len(kept),
                'width_rule': 'width at half prominence (scipy peak_widths, rel_height 0.5), interpolated to q, at least min_width_q',
                'separation_rule': 'peak positions at least min_separation_q apart in q; of two closer peaks the more prominent stays',
                'peak_position': 'three-point parabolic vertex of net intensity, mapped to q by linear interpolation',
                'reference_region_rule': 'a reference position counts as inspected only inside the observed region',
                'q_from': ('supplied q' if profile.axis == 'q_inv_angstrom' else
                           f'4π sin(θ)/λ from supplied 2θ, λ = {measurement.wavelength_angstrom} Å' + (' (Kα1)' if spectrum else '')),
                'spectrum': ('single wavelength' if spectrum is None else
                             f'Kα1 {spectrum.kalpha1_angstrom} Å and Kα2 {spectrum.kalpha2_angstrom} Å, ratio {spectrum.kalpha2_to_kalpha1_ratio}. '
                             'Counts hold both lines. Kα2 is not stripped. Kα2 positions are compared separately and do not count as matched positions.'),
                'refraction_correction_applied': False,
                'coverage_rule': 'union of the ±match_tolerance_q windows around the Kα1 reference positions inside the observed region, divided by its width',
                'absence_rule': ('off' if test is None else
                                 f'for a reference with calculated intensities, a line of at least {test.min_relative_intensity:g}% of its strongest line '
                                 f'and no peak within the match tolerance is absent when the mean intensity within ±{tolerance:g} Å⁻¹ of it stands less than '
                                 f'{test.detection_sigma:g} standard errors above the median of the points 1.5 to 5 tolerances away. Noise: 1.4826 × MAD of '
                                 'first differences / √2 over ±5 tolerances. Signal above that limit without a peak, or too few points, is not assessable.')} | extra
    return Result(measurement_sha256=measurement_sha256, settings_sha256=sha256(canonical(settings)),
                  references_sha256=sha256(canonical(references)), tool=tool_identity(), resolved=resolved,
                  peaks=tuple(peaks), phases=tuple(phases),
                  unexplained_peaks=tuple(p.index for p in peaks if p.status == 'unexplained'),
                  curve={'q': tuple(map(float, q)), 'intensity': tuple(map(float, y)),
                         'background': tuple(map(float, background)), 'net': tuple(map(float, net))},
                  limits=SCOPE,
                  coverage=_coverage([c.q for p in phases for c in p.reflections if c.in_region], tolerance, *observed))


def _flat(value, prefix=''):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            out |= _flat(item, f'{prefix}.{key}' if prefix else key)
        return out
    return {prefix: value}


def compare(settings_a: Settings, a: Result, settings_b: Settings, b: Result) -> dict:
    """What changed between two attempts on one measurement: settings, references, tool, peaks
    matched within the smaller of the two match tolerances, per-reference match counts and
    unexplained peaks. Describes differences only. It does not say which attempt is correct."""
    if a.measurement_sha256 != b.measurement_sha256:
        raise ValueError('Compare attempts on the same measurement')
    flat_a, flat_b = _flat(settings_a.model_dump(mode='json')), _flat(settings_b.model_dump(mode='json'))
    changes = [{'setting': k, 'a': flat_a.get(k), 'b': flat_b.get(k)} for k in sorted(flat_a.keys() | flat_b.keys())
               if flat_a.get(k) != flat_b.get(k)]
    tolerance = min(settings_a.match_tolerance_q, settings_b.match_tolerance_q)
    pairs = sorted(((abs(pa.q - pb.q), pa.index, pb.index) for pa in a.peaks for pb in b.peaks
                    if abs(pa.q - pb.q) <= tolerance))
    used_a, used_b, paired = set(), set(), []
    for _, ia, ib in pairs:
        if ia not in used_a and ib not in used_b:
            used_a.add(ia)
            used_b.add(ib)
            paired.append({'a': ia, 'b': ib, 'delta_q': b.peaks[ib - 1].q - a.peaks[ia - 1].q})
    phases_a, phases_b = {p.id: p for p in a.phases}, {p.id: p for p in b.phases}
    phases = [{'id': key, 'a_matched': phases_a[key].matched if key in phases_a else None,
               'b_matched': phases_b[key].matched if key in phases_b else None,
               'a_in_region': phases_a[key].in_region if key in phases_a else None,
               'b_in_region': phases_b[key].in_region if key in phases_b else None}
              for key in [*phases_a, *(k for k in phases_b if k not in phases_a)]]
    return {'settings_changed': changes, 'references_changed': a.references_sha256 != b.references_sha256,
            'tool_changed': a.tool != b.tool,
            'pairing_tolerance_q': tolerance, 'paired_peaks': sorted(paired, key=lambda p: p['a']),
            'only_a': [p.index for p in a.peaks if p.index not in used_a],
            'only_b': [p.index for p in b.peaks if p.index not in used_b],
            'phases': phases, 'unexplained_a': list(a.unexplained_peaks), 'unexplained_b': list(b.unexplained_peaks),
            'note': 'Differences only. A changed result does not show which analysis is scientifically correct.'}


# ---------------------------------------------------------------------------
# Synthetic software example
# ---------------------------------------------------------------------------

SYNTHETIC_NOTE = ('SYNTHETIC SOFTWARE EXAMPLE generated by phaseeval.gixrd.synthetic_example. '
                  'Not a measurement. Not for evaluation, training or scientific claims.')
_CU_KA1 = 1.5406


def synthetic_example() -> ImportRequest:
    """A generated profile that exercises the workflow: two peaks of invented phase A (a third
    reference position without a peak), one peak shared with invented phase B, one invented
    substrate peak, one peak no reference explains, on a sloped background with a broad hump.
    All phases are invented. Positions are exact by construction, so the example tests software
    behavior, not scientific accuracy."""
    rng = np.random.default_rng(20261105)
    tt = np.round(np.arange(10.0, 80.0 + 1e-9, 0.02), 4)
    lines = [(4.0, 9000.0), (2.0, 5200.0), (2.8284, 3800.0), (3.1355, 2600.0), (2.5, 2000.0)]
    sigma = 0.35 / 2.3548
    signal = 600 + 4000 * np.exp(-0.5 * ((tt - 24.0) / 6.0) ** 2) + 24000 / tt
    for d, height in lines:
        centre = np.degrees(2 * np.arcsin(_CU_KA1 / (2 * d)))
        signal = signal + height * np.exp(-0.5 * ((tt - centre) / sigma) ** 2)
    counts = rng.poisson(signal)
    body = '\n'.join(f'{x:.2f},{int(c)}' for x, c in zip(tt, counts))
    content = f'# {SYNTHETIC_NOTE}\n# Cu Ka1 wavelength 1.5406 A, fixed incidence 0.5 deg.\ntwo_theta_deg,intensity\n{body}\n'
    references = References(phases=(
        ReferencePhase(id='phase-A', name='Invented cubic phase A (a = 4.000 Å)', role='film_candidate',
                       source='Invented for the synthetic example',
                       reflections=(Reflection(d_angstrom=4.0, hkl='100'), Reflection(d_angstrom=2.8284, hkl='110'),
                                    Reflection(d_angstrom=2.3094, hkl='111'), Reflection(d_angstrom=2.0, hkl='200'))),
        ReferencePhase(id='phase-B', name='Invented phase B', role='film_candidate', source='Invented for the synthetic example',
                       reflections=(Reflection(d_angstrom=3.40), Reflection(d_angstrom=2.83), Reflection(d_angstrom=1.70))),
        ReferencePhase(id='substrate', name='Invented substrate reflection', role='substrate',
                       source='Invented for the synthetic example', reflections=(Reflection(d_angstrom=3.1355, hkl='111'),)),
    ))
    return ImportRequest(
        filename='synthetic-gixrd-example.csv', format='csv', content=content,
        specimen=Specimen(label='Synthetic GIXRD example: invented film phases on an invented substrate',
                          source='Generated by PhaseEval software. Not a measurement.', synthetic=True),
        question='Which candidate film phases do the peak positions support, which features come from the substrate, and which peaks remain unexplained?',
        geometry=Geometry(mode='fixed_incidence_detector_scan', incidence_angle_deg=0.5, source_refraction_correction='not_applied'),
        wavelength_angstrom=_CU_KA1, instrument='None (generated)',
        substrate=Substrate(material='Invented substrate', notes='Generated example. The substrate reflection is invented.'),
        references=references)
