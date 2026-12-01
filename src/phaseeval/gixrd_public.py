"""Public GIXRD demonstration: specimen DG_E3b of Jäker et al. (2022), Zenodo 6560384 v3.

Install it into a PhaseEval store from the published archive and two COD structure files:

    PYTHONPATH=src uv run --project launcher python -m phaseeval.gixrd_public \\
        --archive GIXRD.zip --cifs DIR --store STORE

GIXRD.zip comes from https://zenodo.org/records/6560384 (CC-BY-4.0). DIR holds
hematite-COD9000139.cif and SnO2_COD1000062_sg136.cif (COD 9000139 and 1000062). Every input
is checked against the hashes pinned here before anything is stored. The XRDML scan is the
measurement. The CSV and XY exports, the depositor's labelling note and the two structures are
kept byte for byte beside it. Nothing here is an expert label, a reference answer, an
evaluation or a training record. The data has been public since 2022, so it is development
exposed and never a clean holdout.
"""
from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

from phaseeval import gixrd as g

ARCHIVE = 'GIXRD.zip'
ARCHIVE_SHA256 = '33385241a6b279ad05bc2fef44f07e4dd9f35dff0931e1e2479110cabdec861f'
FOLDER = 'Raw Data/Fe2O3/'
XRDML = 'DG_E3b_CoFe2O4_700C_GIXRD_withoutslit.xrdml'
MEMBERS = {  # archive member: (sha256, role, note)
    FOLDER + XRDML: ('0fb8a63ab6704f437e3ff7d6ab5c883f0b1d2c5def04b0cdc0ddf1620a8692ad', None, None),
    FOLDER + 'DG_E3b_CoFe2O4_700C_GIXRD_withoutslit.csv': (
        'cfba853cf86216b4fbe5aa4b64de02a602fb6759ebaa8f632fbae08064d29c71', 'native_export',
        'Depositor CSV export of the same scan. Agreement with the XRDML is checked at install.'),
    FOLDER + 'DG_E3b_CoFe2O4_700C_GIXRD_withoutslit.xy': (
        '5a392af818babc92a129c15323aae4f3ecd85b6ec80def6fcbd0ada3780755a4', 'native_export',
        'Depositor XY export of the same scan. Agreement with the XRDML is checked at install.'),
    'Labelling_Description.rtf': (
        'f33d826c7d8c257102aafc220e153698be80a3e0b2f390609e11db82c98f2729', 'depositor_description',
        'Depositor note: the CoFe2O4 file name is misleading; this sample is described as Fe2O3 after calcination.'),
}
STRUCTURES = {
    'hematite-COD9000139.cif': {
        'sha256': '927c0481e307a95ad9d6a30471381863dcde6c38c610ded84de5d80931a990f7',
        'source': 'https://www.crystallography.net/cod/9000139.html',
        'attribution': 'Blake et al. (1966), via the Crystallography Open Database',
    },
    'SnO2_COD1000062_sg136.cif': {
        'sha256': 'eb42412664d44c175f1bdbd9229719d4e207755107e2abe7180c6cd42a96f16d',
        'source': 'https://www.crystallography.net/cod/1000062.html',
        'attribution': 'Baur and Khan (1971), via the Crystallography Open Database',
    },
}
KALPHA1 = 1.540598
GENERATION = ('Reflection positions calculated with pymatgen XRDCalculator from the CIF at the recorded Cu Kα1 wavelength, '
              'over the measured 2θ range. Only d-spacings and hkl are kept; calculated powder intensities are not used. '
              'hkl reformatted from pymatgen family notation.')
LIMITATION = ('Selected CIF-derived reference lines, not an exhaustive list of possible film reflections: pymatgen XRDCalculator '
              'drops reflections with negligible calculated powder intensity. Film texture and grazing geometry change which '
              'reflections are visible. A line without a peak does not refute a phase, and a coincidence does not prove one.')
# Positions (d in Å, hkl) from candidate-reflections.json, PhaseEval GIXRD audit 2026-11-05, pymatgen 2026.9.24.
HEMATITE = (
    (3.685515645479806, '1 0 -1 2'), (2.702803854252989, '1 0 -1 4'), (2.519, '2 -1 -1 0'), (2.2953333333333332, '0 0 0 6'),
    (2.2083785301414456, '2 -1 -1 3'), (2.0796505109689116, '2 0 -2 2'), (1.842757822739903, '2 0 -2 4'),
    (1.6966200256087358, '2 -1 -1 6'), (1.6373761063233816, '3 -1 -2 1'), (1.6037256011439684, '3 -1 -2 2'),
    (1.6013563379925253, '1 0 -1 8'), (1.4872776183689425, '3 -1 -2 4'), (1.4543453280886673, '3 0 -3 0'),
    (1.414875898650733, '3 -1 -2 5'), (1.3514019271264945, '2 0 -2 8'), (1.3133259704931688, '1 0 -1 10'),
    (1.3078237953427998, '2 -1 -1 9'), (1.2638308057577687, '3 -1 -2 7'), (1.2595, '4 -2 -2 0'),
    (1.2285052151599352, '3 0 -3 6'), (1.2146149027377362, '4 -2 -2 3'), (1.2054441452139546, '4 -1 -3 1'))
CASSITERITE = (
    (3.3502719292618632, '1 1 0'), (2.6441373971642825, '1 0 1'), (2.3690000000000007, '2 0 0'), (2.3089226606066053, '1 1 1'),
    (2.118898015478801, '2 1 0'), (1.764417543946047, '2 1 1'), (1.6751359646309316, '2 2 0'), (1.59325, '0 0 2'),
    (1.4982871553877786, '3 1 0'), (1.4827358377842232, '2 2 1'), (1.4388353462700594, '1 1 2'), (1.4150620721409137, '3 0 1'),
    (1.3558818198931168, '3 1 1'), (1.3220686985821413, '2 0 2'), (1.3140847648575682, '3 2 0'), (1.2734230822110522, '2 1 2'),
    (1.21483724249888, '3 2 1'))
PHASES = (
    ('hematite-cod9000139', 'Hematite α-Fe2O3, COD 9000139', 'film_candidate', 'hematite-COD9000139.cif', HEMATITE),
    ('cassiterite-cod1000062', 'Cassiterite SnO2, COD 1000062 (possible FTO comparison)', 'substrate', 'SnO2_COD1000062_sg136.cif', CASSITERITE),
)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def references() -> g.References:
    return g.References(phases=tuple(
        g.ReferencePhase(id=key, name=name, role=role, source=STRUCTURES[cif]['source'],
                         reflections=tuple(g.Reflection(d_angstrom=d, hkl=hkl) for d, hkl in lines),
                         generation=g.ReferenceGeneration(
                             method=GENERATION, structure_file=cif, structure_sha256=STRUCTURES[cif]['sha256'],
                             structure_source=STRUCTURES[cif]['source'], structure_attribution=STRUCTURES[cif]['attribution'],
                             structure_license='COD open data (CC0); cite the original structure publication',
                             tool='pymatgen.analysis.diffraction.xrd.XRDCalculator', tool_version='2026.9.24',
                             wavelength_angstrom=KALPHA1, limitation=LIMITATION))
        for key, name, role, cif, lines in PHASES))


def _scan_points(text: str, kind: str) -> list[tuple[float, float]]:
    """The angle and intensity rows of a depositor CSV ([Scan points], then Angle,Intensity) or
    XY export. Used only to check agreement with the XRDML, never as the measurement."""
    lines = text.splitlines()
    if kind == 'csv':
        start = lines.index('[Scan points]') + 1
        if lines[start].strip() != 'Angle,Intensity':
            raise ValueError('The CSV export has no Angle,Intensity header after [Scan points]')
        rows = [line.split(',') for line in lines[start + 1:] if line.strip()]
    else:
        rows = [line.split() for line in lines if line.strip()]
    return [(float(a), float(b)) for a, b in rows]


def _agree(xs, ys, rows, name):
    if len(rows) != len(xs) or any(abs(a - x) > 5e-5 or b != y for (a, b), x, y in zip(rows, xs, ys)):
        raise ValueError(f'The {name} export does not match the XRDML scan')


def build(archive: Path, structures: Path) -> tuple[g.ImportRequest, list[tuple[str, str, bytes, str]]]:
    """The import request and companion files, after every pinned hash and export agrees."""
    raw = archive.read_bytes()
    if _sha(raw) != ARCHIVE_SHA256:
        raise ValueError(f'{archive.name} is not the pinned Zenodo 6560384 v3 GIXRD.zip')
    found = {}
    with zipfile.ZipFile(archive) as bundle:
        for member, (sha, _, _) in MEMBERS.items():
            info = bundle.getinfo(member)
            if info.file_size > g.MAX_FILE_BYTES:
                raise ValueError(f'{member} is larger than expected')
            data = bundle.read(info)
            if _sha(data) != sha:
                raise ValueError(f'{member} differs from its pinned hash')
            found[member] = data
    attachments = [(member.rsplit('/', 1)[-1], role, found[member], note) for member, (_, role, note) in MEMBERS.items() if role]
    for name, info in STRUCTURES.items():
        data = (structures / name).read_bytes()
        if _sha(data) != info['sha256']:
            raise ValueError(f'{name} differs from its pinned hash')
        attachments.append((name, 'reference_structure', data, info['attribution']))
    xml = found[FOLDER + XRDML].decode('utf-8')
    parsed = g.PARSERS['panalytical_xrdml'](xml)
    for member, kind in ((FOLDER + XRDML[:-6] + '.csv', 'csv'), (FOLDER + XRDML[:-6] + '.xy', 'xy')):
        _agree(parsed['x'], parsed['y'], _scan_points(found[member].decode('utf-8'), kind), kind.upper())
    request = g.ImportRequest(
        filename=XRDML, format='panalytical_xrdml', content=xml,
        specimen=g.Specimen(label='Fe2O3 film after 700 °C calcination on FTO-coated glass (depositor description), sample DG_E3b',
                            source='Jäker et al. (2022), Zenodo 10.5281/zenodo.6560384 v3, GIXRD.zip. CC-BY-4.0.'),
        question=('Which supplied reference positions (hematite, and cassiterite as a possible FTO comparison) lie within tolerance '
                  'of detected peaks, and which peaks have no reference position? A position coincidence does not prove a phase.'),
        geometry=g.Geometry(mode='fixed_incidence_detector_scan', incidence_angle_deg=parsed['omega'], source_refraction_correction='not_stated'),
        instrument="PANalytical X'Pert PRO (PW3050/60), Cu tube, parallel-beam mirror, 0.18° parallel plate collimator, Xe proportional detector",
        substrate=g.Substrate(material='FTO-coated glass (per publication)',
                              notes='The cassiterite SnO2 reference is a possible comparison for the FTO layer. It does not show that the layer is pure SnO2.'),
        references=references(),
        public_source=g.PublicSource(
            url='https://zenodo.org/records/6560384', doi='10.5281/zenodo.6560384', version='v3', license='CC-BY-4.0',
            attribution='Jäker, Koziej, Detlefs, Aegerter, Fonjallaz, Städler and Kyburz (2022)', archive=ARCHIVE,
            archive_sha256=ARCHIVE_SHA256, archive_member=FOLDER + XRDML, publication='https://ore.eu/article/view/230',
            context=('The file name says CoFe2O4. The depositor note Labelling_Description.rtf states that the experimenter omitted the '
                     'Co precursor and that this sample is Fe2O3 after calcination at 700 °C. That is published context, not an '
                     'independent phase identification. The publication describes FTO-coated glass substrates.'),
            intended_use=('Interactive public-data demonstration of the analysis workflow. Not a benchmark, evaluation, training or '
                          'scientific acceptance record. Public since 2022, so never a clean holdout.')))
    return request, attachments


def install(store_root: Path, archive: Path, structures: Path, imported_by: str = 'gixrd-public-demo') -> str:
    from phaseeval.workbench.cli import open_store
    from phaseeval.workbench.gixrd_review import store_measurement
    request, attachments = build(archive, structures)
    return store_measurement(open_store(store_root, store_root / 'imports'), imported_by, request, attachments)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='python -m phaseeval.gixrd_public', description=__doc__.split('\n\n')[0])
    parser.add_argument('--archive', type=Path, required=True, help='GIXRD.zip from Zenodo record 6560384 v3')
    parser.add_argument('--cifs', type=Path, required=True, help='folder with the two pinned COD structure files')
    parser.add_argument('--store', type=Path, required=True, help='the PhaseEval workbench store root')
    args = parser.parse_args(argv)
    print(install(args.store, args.archive, args.cifs))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
