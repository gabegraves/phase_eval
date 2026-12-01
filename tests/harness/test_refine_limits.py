"""The function-only agent must receive the assumptions saved with a fit."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import json
import sys

import pytest


def test_fit_limits_reach_the_agent_summary(tmp_path, monkeypatch):
    physics = Path(__file__).resolve().parents[2] / 'harness/physics'
    monkeypatch.syspath_prepend(str(physics))
    spec = importlib.util.spec_from_file_location('refine_limits', physics / 'refine.py')
    refine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(refine)
    evidence = SimpleNamespace(comparison_available=True,
                               rietveld_degraded_after_good_pawley=False,
                               pawley_rwp=3.3, rietveld_rwp=3.5)
    text = '\n'.join(refine.summary_lines(
        tmp_path, {'refinement_failed': False}, [], [], evidence))
    assert refine.PROFILE_CAVEAT in text
    assert refine.QUANTITY_BASIS in text
    assert 'Cu radiation' in text
    assert 'conditional fit estimates, not total uncertainty' in text
    assert 'false value for the degradation flag do not establish phase identity' in text


@pytest.mark.parametrize('pawley_only,failed,converged,expected', [
    (False, True, False, 2), (False, False, False, 2),
    (False, False, True, 0), (True, False, True, 0),
])
def test_cli_reports_failed_final_stage_after_preserving_artifacts(tmp_path, monkeypatch, pawley_only, failed, converged, expected):
    from phaseeval.refinement.protocol import RefinementOutput, RefinementStage, StageResult
    root = Path(__file__).resolve().parents[2]
    physics = root / 'harness/physics'
    monkeypatch.syspath_prepend(str(physics))
    spec = importlib.util.spec_from_file_location('refine_exit', physics / 'refine.py')
    refine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(refine)
    stage = RefinementStage.PAWLEY if pawley_only or failed else RefinementStage.RIETVELD
    def engine(self, request, config):
        result = StageResult(stage=stage, phases=[], rwp=5, rp=4, rpb=8, rexp=2,
                             gof=2.5, rho=0, converged=converged, elapsed_seconds=1, iteration_count=1,
                             dia_data={k: [1, 2] for k in ('two_theta','observed','calculated','difference')})
        return RefinementOutput('fit', request.working_dir, refinement_failed=failed,
                                failure_reason='synthetic timeout' if failed else None, **{stage.value: result})
    monkeypatch.setattr(refine.BGMNBackend, 'refine', engine)
    monkeypatch.setattr(sys, 'argv', ['refine.py', '--input-dir', str(root / 'harness/examples/dev006/input'),
        '--output-dir', str(tmp_path), '--case', 'DEV006', '--candidates', 'cod_1010093', '--run-label', 'fit',
        *(['--pawley-only'] if pawley_only else [])])
    assert refine.main() == expected
    assert (tmp_path / 'fit' / (stage.value + '.csv')).is_file()
    assert (tmp_path / 'fit/request.json').is_file()
    assert json.loads((tmp_path / 'fit/result.json').read_text())[stage.value]['converged'] == converged
