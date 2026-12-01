"""Structure library for GIXRD candidate retrieval.

A library is a folder: structures.json (the index) and the structure files it names. The server
reads the folder named by PHASEEVAL_GIXRD_STRUCTURES. Each entry states where its structure came
from and under which terms. Use open sources only, for example the Crystallography Open Database
or an open-access publication.

- search() lists the entries whose elements all belong to the elements asked for, so a search for
  Ba, Zr, S and O also returns the binary sulfides and oxides. It returns no reflections.
- reference() calculates one entry's powder reflections for a measurement: positions and intensities
  with pymatgen's XRDCalculator at the measurement wavelength, inside the measured q range. Each
  intensity is in percent of the entry's strongest calculated line anywhere, not only in the range.

A calculated powder pattern is a candidate, not an answer. Film texture changes measured
intensities, so calculated intensities here only say which lines count as strong (gixrd.AbsenceTest).
Nothing here is an expert label, an evaluation or a training record.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from phaseeval import gixrd as g

STRUCTURES_ENV = 'PHASEEVAL_GIXRD_STRUCTURES'
INDEX = 'structures.json'
MAX_REFLECTIONS = 500  # gixrd.ReferencePhase's bound
MAX_ELEMENTS = 8
GENERATION = ('Powder reflections calculated with pymatgen XRDCalculator from the structure file at the measurement wavelength '
              '(Kα1 for a Kα1/Kα2 source), inside the measured q range. relative_intensity is the calculated powder intensity in percent '
              'of the strongest calculated line of this structure at any angle. Lines below {cutoff:g}% are left out. '
              'hkl is the first of the symmetry-equivalent families pymatgen merges at one position.')
LIMITATION = ('Calculated for a random powder. Film texture and grazing geometry change measured intensities and can suppress '
              'reflections. The lattice parameters are those of the structure file; a film can be strained or off-stoichiometric. '
              'A position coincidence does not prove a phase, and one absent line does not refute a textured film.')
Element = Annotated[str, Field(pattern=r'^[A-Z][a-z]?$')]


class Entry(g.Model):
    id: g.PhaseID
    name: g.Text  # the phase as a diffraction scientist names it, for example "Hematite α-Fe2O3"
    file: g.FileName
    sha256: g.Sha256
    source: g.Text  # the database entry or publication
    attribution: g.Text
    license: g.Text
    note: g.LongText | None = None  # measurement conditions and caveats of this structure


class Index(g.Model):
    schema_version: Literal['gixrd-structure-library.v1'] = 'gixrd-structure-library.v1'
    entries: tuple[Entry, ...] = Field(min_length=1, max_length=5000)

    @model_validator(mode='after')
    def unique(self):
        if len({e.id for e in self.entries}) != len(self.entries):
            raise ValueError('Each structure id appears once')
        return self


class Library:
    """One verified library folder. Structures are parsed on first use and kept."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.index = Index.model_validate_json((directory / INDEX).read_bytes())
        self.entries = {e.id: e for e in self.index.entries}
        self._parsed: dict[str, object] = {}
        self._lock = threading.Lock()
        for entry in self.index.entries:
            raw = (directory / entry.file).read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry.sha256:
                raise ValueError(f'Structure file {entry.file} differs from the hash in {INDEX}')

    def structure(self, entry_id: str):
        from pymatgen.core import Structure
        with self._lock:
            if entry_id not in self._parsed:
                if entry_id not in self.entries:
                    raise LookupError(f'No structure {entry_id} in the library')
                self._parsed[entry_id] = Structure.from_file(self.directory / self.entries[entry_id].file)
            return self._parsed[entry_id]

    def describe(self, entry_id: str) -> dict:
        entry, structure = self.entries[entry_id], self.structure(entry_id)
        return {'id': entry.id, 'name': entry.name, 'formula': structure.composition.reduced_formula,
                'elements': sorted(e.symbol for e in structure.composition.elements),
                'space_group': structure.get_space_group_info(symprec=0.01)[0], 'source': entry.source,
                'attribution': entry.attribution, 'license': entry.license, 'note': entry.note}


_CACHE: dict[tuple[str, float], Library] = {}


def configured() -> Library | None:
    """The server's library, or None when PHASEEVAL_GIXRD_STRUCTURES is not set. A changed index is read again."""
    folder = os.environ.get(STRUCTURES_ENV, '').strip()
    if not folder:
        return None
    directory = Path(folder)
    key = (str(directory), (directory / INDEX).stat().st_mtime)
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = Library(directory)
    return _CACHE[key]


def _library() -> Library:
    found = configured()
    if found is None:
        raise LookupError(f'No structure library is configured on this server ({STRUCTURES_ENV})')
    return found


def search(elements, library: Library | None = None) -> dict:
    """Entries whose elements all belong to the requested elements, fewest elements last."""
    library = library or _library()
    wanted = set(elements)
    if not 1 <= len(wanted) <= MAX_ELEMENTS:
        raise ValueError(f'Name 1 to {MAX_ELEMENTS} elements')
    # ponytail: every structure is parsed on the first search. Fine for a curated library of tens;
    # a library of thousands needs the elements in the index.
    rows = [library.describe(e.id) for e in library.index.entries]
    found = [r for r in rows if set(r['elements']) <= wanted]
    return {'elements': sorted(wanted), 'items': sorted(found, key=lambda r: (-len(r['elements']), r['name'])),
            'library_size': len(rows),
            'note': 'Library entries whose elements all belong to the requested elements. A candidate list, not an answer. '
                    'The library does not hold every known phase.'}


def reference(entry_id: str, role: str, wavelength: float, q_min: float, q_max: float, min_relative_intensity: float = 1.0,
              library: Library | None = None) -> g.ReferencePhase:
    from pymatgen.analysis.diffraction.xrd import XRDCalculator
    library = library or _library()
    structure = library.structure(entry_id)
    entry = library.entries[entry_id]
    pattern = XRDCalculator(wavelength=wavelength).get_pattern(structure, scaled=True, two_theta_range=None)
    lines = []
    for d, intensity, families in zip(pattern.d_hkls, pattern.y, pattern.hkls):
        q = 2 * math.pi / float(d)
        if q_min <= q <= q_max and intensity >= min_relative_intensity:
            lines.append(g.Reflection(d_angstrom=float(d), hkl=' '.join(str(i) for i in families[0]['hkl']),
                                      relative_intensity=round(min(100.0, float(intensity)), 4)))
    if not lines:
        raise ValueError(f'{entry.name} has no calculated line of at least {min_relative_intensity:g}% inside the measured range')
    if len(lines) > MAX_REFLECTIONS:
        raise ValueError(f'{entry.name} has {len(lines)} calculated lines of at least {min_relative_intensity:g}% inside the measured range. '
                         f'At most {MAX_REFLECTIONS} are kept: raise min_relative_intensity.')
    return g.ReferencePhase(id=entry.id, name=entry.name, role=role, source=entry.source, reflections=tuple(lines),
                            generation=g.ReferenceGeneration(
                                method=GENERATION.format(cutoff=min_relative_intensity), structure_file=entry.file, structure_sha256=entry.sha256,
                                structure_source=entry.source, structure_attribution=entry.attribution, structure_license=entry.license,
                                tool='pymatgen.analysis.diffraction.xrd.XRDCalculator', tool_version=version('pymatgen'),
                                wavelength_angstrom=wavelength, limitation=LIMITATION))


def references(measurement: g.Measurement, profile: g.Profile, choices, min_relative_intensity: float,
               library: Library | None = None) -> g.References:
    """The reference set of one attempt, from library structures: choices are (entry id, role) pairs."""
    if measurement.wavelength_angstrom is None:
        raise ValueError('Library references need the measurement wavelength: calculated intensities depend on it')
    q = g.q_axis(profile, measurement.wavelength_angstrom)
    return g.References(phases=tuple(
        reference(entry_id, role, measurement.wavelength_angstrom, float(q[0]), float(q[-1]), min_relative_intensity, library)
        for entry_id, role in choices))
