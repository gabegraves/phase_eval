"""A missing R-factor line is missing evidence, never a 0.0 fit (detrix_xrd check E12, ledger row E11)."""
from pathlib import Path

import pytest
from phaseeval.refinement.bgmn.result_parser import BGMNParseError, parse_lst, to_stage_result
from phaseeval.refinement.protocol import RefinementStage

NATIVE = Path(__file__).parents[1] / 'workbench/fixtures/dev006_bgmn/DEV006_rietveld.lst'


def test_a_complete_lst_gives_its_r_factors():
    data = parse_lst(NATIVE)
    assert (data['rwp'], data['rexp']) == (3.52, 1.94)
    assert to_stage_result(data, None, RefinementStage.RIETVELD, {}, 0).rwp == 3.52


def test_an_lst_without_its_r_factor_line_reads_as_missing(tmp_path):
    lst = tmp_path / 'fit.lst'
    lst.write_text(''.join(line for line in NATIVE.read_text().splitlines(keepends=True) if 'Rwp=' not in line))
    data = parse_lst(lst)
    assert data['rwp'] is None and data['source_present']['rwp'] is False
    with pytest.raises(BGMNParseError, match='rwp'):
        to_stage_result(data, None, RefinementStage.RIETVELD, {}, 0)


def test_an_unreadable_r_factor_is_present_but_has_no_value(tmp_path):
    lst = tmp_path / 'fit.lst'
    lst.write_text(NATIVE.read_text().replace('Rwp=3.52%', 'Rwp=UNDEF%'))
    data = parse_lst(lst)
    assert data['rwp'] is None and data['source_present']['rwp'] is True


def test_a_missing_lst_is_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        parse_lst(tmp_path / 'absent.lst')
