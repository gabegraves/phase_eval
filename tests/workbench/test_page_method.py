"""Method review page chronology, validation, and retry behavior."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "src/phaseeval/api/assets/workbench.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def run_js(tmp_path: Path, expression: str) -> object:
    harness = tmp_path / "method.js"
    harness.write_text(
        """
const fs = require("node:fs"), vm = require("node:vm");
const src = fs.readFileSync(process.argv[2], "utf8");
const listeners = {};
const ctx = vm.createContext({console, URL, URLSearchParams, setTimeout, clearTimeout, listeners, document: {addEventListener: (type, callback) => listeners[type] = callback}});
vm.runInContext(src.slice(0, src.indexOf('\\n// ---- page wiring')), ctx);
vm.runInContext(src.slice(src.indexOf('document.addEventListener("input"'), src.indexOf('document.addEventListener("keydown"')), ctx);
Promise.resolve(vm.runInContext(process.argv[3], ctx)).then(x => process.stdout.write(JSON.stringify(x)));
"""
    )
    result = subprocess.run(
        ["node", str(harness), str(SCRIPT), expression],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return json.loads(result.stdout)


TRACE = json.dumps(
    [
        {"source": "task", "message": "Initial task", "calls": []},
        {
            "source": "agent",
            "message": "Try two checks",
            "calls": [
                {"call_index": 7, "tool": "exec", "command": "first", "output": "first result"},
                {"call_index": 8, "tool": "exec", "command": "second", "output": "sibling result"},
            ],
        },
        {"source": "context", "message": "Late context", "calls": []},
        {"source": "agent", "message": "Final prose with no calls", "calls": []},
    ]
)


@needs_node
def test_events_keep_late_context_and_final_prose_in_recorded_order(tmp_path: Path) -> None:
    events = run_js(tmp_path, f"methodEvents({TRACE}).map(x => [refKey(x.ref), x.kind, x.text])")
    assert events == [
        ["0:message", "message", "Initial task"],
        ["1:message", "message", "Try two checks"],
        ["1:7", "call", "first"],
        ["1:8", "call", "second"],
        ["2:message", "message", "Late context"],
        ["3:message", "message", "Final prose with no calls"],
    ]


@needs_node
def test_claim_cues_quote_agent_statements_link_events_and_do_not_judge(tmp_path: Path) -> None:
    trace = [
        {"source": "task", "message": "Microabsorption accuracy ±90% <script>secret</script>", "calls": []},
        {"source": "agent", "message": "Accuracy is ±10%.", "calls": []},
        {"source": "agent", "message": "Accuracy is ±3–5% per phase. <img src=x onerror=alert(1)>\nResiduals are characteristic microabsorption, not structural mismatch.", "calls": []},
    ]
    result = run_js(tmp_path, f"(() => {{ const t={json.dumps(trace)}, M=methodState('test'), before=JSON.stringify(M.draft); return {{prompts:methodClaimPrompts(t), html:methodClaimPanel(t,'test'), unchanged:before===JSON.stringify(M.draft)}}; }})()")
    assert len(result["prompts"]) == 2
    assert all(p["ref"]["turn_index"] == 2 for p in result["prompts"])
    assert "±3–5%" in result["html"] and "treat it as a hypothesis" in result["html"]
    assert 'data-ref="2:message"' in result["html"]
    assert "<img" not in result["html"] and "&lt;img" in result["html"]
    assert "±90%" not in result["html"] and "±10%" not in result["html"]
    assert "Excerpts do not establish support" in result["html"] and result["unchanged"]


@needs_node
def test_claim_cues_leave_unrelated_traces_alone(tmp_path: Path) -> None:
    assert run_js(tmp_path, f"methodClaimPanel({TRACE})") == ""


@needs_node
def test_a_session_refusal_is_not_retried_and_sends_no_bearer(tmp_path: Path) -> None:
    result = run_js(tmp_path, """(async () => {
      const requests=[]; S.user={id:'u'};
      PhaseEvalSession={fetch:async (url, init)=>{requests.push({url, auth:init.headers.Authorization ?? null, body:init.body});return {status:401,ok:false};}};
      try {await call('postTrajectoryReview',{digest:'a'},{body:{submission_id:'same'}});} catch(e) {return {status:e.status,requests,user:S.user};}
    })()""")
    assert result["status"] == 401
    assert result["requests"] == [{"url": "/api/attempts/snapshots/a/trajectory-review", "auth": None, "body": '{"submission_id":"same"}'}]
    assert result["user"] == {"id": "u"}  # the helper, not this page, decides that the session ended


@needs_node
def test_a_signed_out_page_sends_nothing(tmp_path: Path) -> None:
    result = run_js(tmp_path, """(async () => {
      let sent=0; PhaseEvalSession={fetch:async ()=>{sent+=1;return {ok:true,status:200,json:async()=>({})};}};
      try {await call('whoami');} catch(e) {return {status:e.status,sent};}
    })()""")
    assert result == {"status": 401, "sent": 0}


@needs_node
def test_selected_call_prefix_contains_only_earlier_turns_not_sibling_results(tmp_path: Path) -> None:
    html = run_js(
        tmp_path,
        f"(() => {{ const t={TRACE}, e=methodEvents(t).find(x => refKey(x.ref)==='1:7'); return methodPrefix(t,e); }})()",
    )
    assert "Initial task" in html
    assert "first result" not in html
    assert "sibling result" not in html
    assert "Late context" not in html
    assert "Final prose" not in html


@needs_node
def test_validation_separates_evidence_error_and_actual_repair(tmp_path: Path) -> None:
    errors = run_js(
        tmp_path,
        """(() => {
          const M={draft:blankMethodDraft()};
          M.draft.verdict='fail'; M.draft.note='wrong turn';
          const a=methodDraftError(M);
          M.draft.earliest_error={turn_index:1,call_index:7};
          const b=methodDraftError(M);
          M.draft.evidence=[{turn_index:0,call_index:null}]; M.draft.repair_status='repaired';
          const c=methodDraftError(M);
          M.draft.observed_repair={turn_index:3,call_index:null};
          return [a,b,c,methodDraftError(M)];
        })()""",
    )
    assert errors == [
        "Fail needs an earliest error.",
        "Fail needs evidence.",
        "Repaired requires an observed later repair, and other statuses cannot cite one.",
        "",
    ]


@needs_node
def test_pass_requires_linked_evidence(tmp_path: Path) -> None:
    errors = run_js(
        tmp_path,
        """(() => { const M={draft:blankMethodDraft()}; M.draft.verdict='pass'; M.draft.note='supported'; const a=methodDraftError(M); M.draft.evidence=[{turn_index:0,call_index:null}]; return [a,methodDraftError(M)]; })()""",
    )
    assert errors == ["Pass needs evidence.", ""]


@needs_node
def test_failed_save_retry_reuses_submission_and_saved_edit_supersedes_it(tmp_path: Path) -> None:
    result = run_js(
        tmp_path,
        """(() => {
          const M={draft:blankMethodDraft(),saved:null,submissionId:null};
          M.draft.verdict='defer'; M.draft.note='trace missing';
          const first=methodRequest(M,'d');
          const retry=methodRequest(M,'d');
          M.saved={submission_id:first.submission_id}; M.submissionId=null; M.draft.note='new note';
          const correction=methodRequest(M,'d');
          return [first.submission_id,retry.submission_id,correction.submission_id,correction.supersedes];
        })()""",
    )
    assert result[0] == result[1]
    assert result[2] != result[0]
    assert result[3] == result[0]


@needs_node
def test_select_events_keep_refs_and_restore_repair_status_enum(tmp_path: Path) -> None:
    result = run_js(
        tmp_path,
        f"""(() => {{
          const M={{data:{{trace:{TRACE}}},draft:blankMethodDraft()}};
          updateMethodSelect(M,'earliest_error','1:7');
          updateMethodSelect(M,'repair_status','repaired');
          updateMethodSelect(M,'observed_repair','3:message');
          return [M.draft.earliest_error,M.draft.observed_repair,M.draft.repair_status,
            methodControlValue('earliest_error',M.draft.earliest_error),
            methodControlValue('observed_repair',M.draft.observed_repair),
            methodControlValue('repair_status',M.draft.repair_status)];
        }})()""",
    )
    assert result == [
        {"turn_index": 1, "call_index": 7},
        {"turn_index": 3, "call_index": None},
        "repaired",
        "1:7",
        "3:message",
        "repaired",
    ]


@needs_node
def test_method_and_outcome_restore_refits_but_outcome_labels_load_once(tmp_path: Path) -> None:
    result = run_js(
        tmp_path,
        """(async () => {
          S.queue=[{digest:'d'}]; S.mode='method';
          const restored=[];
          status=()=>{}; render=()=>view();
          window={scrollTo:()=>{}}; sessionStorage={getItem:()=>null};
          call=async(name)=> {
            if(name==='trajectoryReview') return {trace:[],reviews:[]};
            if(name==='review') return {digest:'d',steps:[]};
            if(name==='labels') return [{item:'scientific',answer:'yes'}];
            return [];
          };
          restoreRefits=async()=>restored.push('refits');
          loadComposition=async()=>restored.push('composition');
          loadReveal=async()=>restored.push('reveal');
          await openSnapshot(0);
          const existed=Boolean(S.views.d);
          S.mode='outcome'; await openSnapshot(0); await openSnapshot(0);
          return [existed,S.views.d.labels['L|scientific|'].answer,restored,S.views.d.outcomeLoaded];
        })()""",
    )
    assert result == [True, "yes", ["refits", "refits", "composition", "reveal"], True]


@needs_node
def test_tool_descriptions_explain_requests_without_claiming_success(tmp_path: Path) -> None:
    result = run_js(tmp_path, """(() => {
      const calls=[
        {tool:'case_brief',command:'{}',output:'failed'},
        {tool:'candidates',command:'{}'},
        {tool:'screen',command:'{}'},
        {tool:'screen',command:JSON.stringify({residual:'fit_2'})},
        {tool:'refine',command:JSON.stringify({candidates:['phase_a'],run_label:'fit_2',pawley_only:true})},
        {tool:'screen',command:'invalid JSON'},
        {tool:'write_analysis',command:'{}'},
        {tool:'unknown',command:'<raw>'}
      ];
      const events=methodEvents([{source:'agent',calls}]);
      return [events.map(e=>e.text),methodEventBody(events[0]),methodEventBody(events[7])];
    })()""")
    descriptions, brief, unknown = result
    assert "chemistry" in descriptions[0]
    assert "candidate structures" in descriptions[1]
    assert "ranking" in descriptions[2]
    assert "residual peaks from fit fit_2" in descriptions[3]
    assert "Pawley profile fit with phase_a, saved under fit_2" in descriptions[4]
    assert "inspect the recorded inputs" in descriptions[5]
    assert "validation and saving" in descriptions[6]
    assert "Read specimen context" in brief
    assert "<summary>Recorded inputs</summary><pre>{}</pre>" in brief
    assert "failed" in brief
    assert "&lt;raw&gt;" in unknown


@needs_node
def test_pattern_view_opens_without_trajectory_and_keeps_method_draft(tmp_path: Path) -> None:
    result = run_js(tmp_path, """(async () => {
      const initialMode=S.mode, requested=[];
      S.queue=[{digest:'d'},{digest:'other'}];
      status=()=>{}; render=()=>view(); window={scrollTo:()=>{}};
      sessionStorage={getItem:()=>null};
      call=async(name)=>{
        requested.push(name);
        if(name==='trajectoryReview') return {trace:[],reviews:[]};
        return name==='review' ? {digest:'d',steps:[]} : [];
      };
      restoreRefits=loadComposition=loadReveal=async()=>{};
      await openSnapshot(0);
      const patternRequests=[...requested];
      S.mode='method'; await openSnapshot(0);
      const M=methodState('d'); M.draft.note='Keep my unfinished interpretation';
      M.selected={turn_index:2,call_index:0};
      S.mode='outcome'; await openSnapshot(0);
      const hasPattern=Array.isArray(S.ep.steps);
      S.mode='method'; await openSnapshot(0);
      await openSnapshot(1);
      return [initialMode,patternRequests.includes('trajectoryReview'),hasPattern,
        M.draft.note,M.selected,methodDirty(M),S.ep.digest];
    })()""")
    assert result == ["outcome", False, True, "Keep my unfinished interpretation",
                      {"turn_index": 2, "call_index": 0}, True, "d"]


@needs_node
def test_id_only_answer_names_its_cif_without_claiming_missing_answer(tmp_path: Path) -> None:
    html = run_js(tmp_path, "phaseNames({id:'cod_1010093',cif:{formula:'NiO',sg:'Fm-3m'},reported:{}})")
    assert "<b>NiO</b>" in html and "cod_1010093" in html
    assert "Available details from CIF" in html
    assert "not recorded" not in html


@needs_node
def test_earliest_error_preserves_selected_evidence_and_requires_explicit_removal(tmp_path: Path) -> None:
    result = run_js(tmp_path, f"""(() => {{
      const e={{digest:'test'}}, M=methodState(e.digest); M.data={{trace:{TRACE}}};
      M.draft={{...blankMethodDraft(),verdict:'fail',note:'wrong step',evidence:[{{turn_index:0,call_index:null}},{{turn_index:1,call_index:7}}]}};
      updateMethodSelect(M,'earliest_error','1:7');
      const kept=M.draft.evidence.length, error=methodDraftError(M), html=methodReview(e);
      M.draft.evidence=M.draft.evidence.slice(0,1);
      return [kept,error,html,methodDraftError(M)];
    }})()""")
    assert result[0] == 2
    assert result[1].startswith("Prior evidence must precede")
    checkbox = result[2].split('data-method-evidence="1:7"')[1].split('>')[0]
    assert "checked" in checkbox and "disabled" not in checkbox
    assert "Prior evidence" in result[2] and "Mark the faulty step" in result[2]
    assert result[3] == ""


@needs_node
def test_recorded_residual_screen_survives_k2_omission_and_escapes_prose(tmp_path: Path) -> None:
    result = run_js(tmp_path, r"""(() => {
      const output='Largest positive residual peaks (observed intensity the fit misses):\n  32.76 deg (d 2.731 A): 2.8%; lines nearby: none <script>alert(1)</script>';
      const e={digest:'test',trace:[{calls:[{call_index:4,output}]}],residual_peaks:[]};
      S.ep=e;
      return [peakPanel(e),recordedResidualScreens({}),recordedPeakText('999.0 deg (d invalid)')];
    })()""")
    assert 'data-angle="32.76"' in result[0]
    assert "none listed" in result[0] and "Recorded residual screens" in result[0]
    assert "&lt;script&gt;" in result[0] and "<script>" not in result[0]
    assert result[1] == "" and "<button" not in result[2]


@needs_node
def test_peak_link_opens_pattern_without_dropping_method_draft(tmp_path: Path) -> None:
    result = run_js(tmp_path, """(async () => {
      S.ep={digest:'test'}; S.mode='method'; S.i=0;
      const M=methodState('test'); M.draft.note='unsaved assessment';
      openSnapshot=async () => {S.ep={digest:'test',fit:{two_theta:[10,90]}};S.range=null;};
      render=()=>{}; document={querySelector:()=>null};
      await inspectAngle(32.76);
      return [S.mode,S.range,M.draft.note];
    })()""")
    assert result[0] == "outcome" and result[1] == pytest.approx([32.06, 33.46])
    assert result[2] == "unsaved assessment"


@needs_node
def test_drafts_are_principal_scoped_and_newer_reviews_are_not_overwritten(tmp_path):
    result = run_js(tmp_path, """(() => {
      const stored = new Map();
      localStorage={getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v)};
      S.me='reviewer-a'; const M=methodState('a');
      M.draft.note='Unfinished observation'; persistMethodDraft('a');
      restoreMethod(M,null); restoreLocalMethod('a');
      const restored=M.draft.note;
      S.me='reviewer-b'; restoreMethod(M,null); restoreLocalMethod('a');
      const other=M.draft.note;
      S.me='reviewer-a'; restoreMethod(M,{submission_id:'new',note:'newer server review'});
      restoreLocalMethod('a');
      return [restored,other,M.draft.note,M.storageError,stored.size];
    })()""")
    assert result[:3] == ['Unfinished observation', '', 'newer server review']
    assert 'newer review' in result[3]
    assert result[4] == 1


@needs_node
def test_autosave_preserves_edits_made_during_request(tmp_path):
    result = run_js(tmp_path, """(async () => {
      S.ep={digest:'a'}; S.me='r'; S.queue=[S.ep];
      localStorage={setItem:()=>{}}; render=status=()=>{};
      const M=methodState('a'); M.draft.verdict='defer'; M.draft.note='first';
      call=async (name,params,{body})=>{M.draft.note='edited in flight'; return {...body,submission_id:'stored'};};
      scheduleMethodSave=()=>{};
      await saveMethodReview('a');
      return [M.saved.note,M.draft.note,methodDirty(M),M.saved.submission_id,M.submissionId,S.queue[0].method_verdict];
    })()""")
    assert result == ['first','edited in flight',True,'stored',None,'defer']


@needs_node
def test_refits_restore_from_server_with_distinct_action_targets(tmp_path):
    result = run_js(tmp_path, """(async () => {
      sessionStorage={getItem:()=>null};
      call=async(name,params)=>name==='ownRefits' ? {items:[{digest:'one'},{digest:'two'}]} : {fit:{rwp:2}};
      const V={refits:[]}; await restoreRefits({digest:'snapshot',origin:'parent'},V);
      return V.refits.map(r=>[r.id,r.child.digest,r.child.rwp]);
    })()""")
    assert result == [['one','one',2],['two','two',2]]


@needs_node
def test_giwaxs_support_zoom_preserves_gaps_and_full_range(tmp_path):
    zoom, full = run_js(tmp_path, """(() => {
      const data={profile:{x:[0,1,2,3,4],intensity:[0,5,0,8,0],covered_count:[0,2,0,1,0],usable:[false,true,false,true,false]},summary:{coordinate:{axis:'qz',definition:'q=2pi/d'}}};
      return [giwaxsProfile(data),giwaxsProfile(data,true)];
    })()""")
    assert 'Usable support interval' in zoom and '2 of 5 native bins usable' in zoom
    assert 'M70.00,' in zoom and 'M890.00,' in zoom and 'L890.00,' not in zoom
    assert 'Full native coordinate range' in full
    assert '>0.000<' in full and '>4.000<' in full


@needs_node
def test_map_uses_equal_reciprocal_coordinate_scales(tmp_path):
    html = run_js(tmp_path, "giwaxsImage({image:'data:image/png;base64,',summary:{coordinate_extents:{qr:[-10,60],qz:[-5,60]}}},'map')")
    import re
    width, height = map(float, re.search(r'<image[^>]+width="([\d.]+)" height="([\d.]+)"', html).groups())
    assert width / height == pytest.approx(70 / 65)
    assert 'Equal coordinate scale' in html
    # Signed, non-round extents: equal q scale holds, and the round ticks, including 0, sit at their own q.
    signed = run_js(tmp_path, "giwaxsImage({image:'data:image/png;base64,',summary:{coordinate_extents:{qr:[-18.06,58.15],qz:[-4.98,60.42]}}},'map')")
    left, top, width, height = map(float, re.search(r'<image x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', signed).groups())
    scale = width / (58.15 + 18.06)
    assert height / (60.42 + 4.98) == pytest.approx(scale)
    qr_ticks = {t: float(x) for x, t in re.findall(r'<text x="([-\d.]+)" y="[-\d.]+" text-anchor="middle">(-?\d+)</text>', signed)}
    qz_ticks = {t: float(y) - 5 for y, t in re.findall(r'<text x="[-\d.]+" y="([-\d.]+)" text-anchor="end">(-?\d+)</text>', signed)}
    assert list(qr_ticks) == ["-10", "0", "10", "20", "30", "40", "50"] and list(qz_ticks) == ["0", "10", "20", "30", "40", "50", "60"]
    assert qr_ticks["0"] == pytest.approx(left + 18.06 * scale) and qr_ticks["50"] == pytest.approx(left + 68.06 * scale)
    assert qz_ticks["0"] == pytest.approx(top + height - 4.98 * scale) and qz_ticks["60"] == pytest.approx(top + height - 64.98 * scale)
    assert "-18.06" not in signed and "missing wedge" in signed


@needs_node
def test_decision_tree_pairs_only_bound_observations_and_preserves_refs(tmp_path):
    result=run_js(tmp_path, """(() => {
      const t=[{source:'system',message:'Setup'}, {source:'tool',calls:[]},
        {source:'user',message:'Task'}, {source:'agent',message:'Inspect',calls:[{tool:'read_evidence',call_index:4,event_id:'a'}]},
        {source:'tool',calls:[{tool:'read_evidence',call_index:4,event_id:'a',output:'error: unknown handle'}]},
        {source:'context',message:'Later context'},
        {source:'tool',calls:[{tool:'read_evidence',call_index:4,event_id:'different',output:'unmatched'}]},
        {source:'agent',message:'Final'}];
      const g=methodGroups(t),events=methodEvents(t),selected=events.find(e=>refKey(e.ref)==='3:4');
      const filtered=methodTree(t,selected,{traceErrors:true});
      const detail=methodEventBody(selected,events);
      return [g.map(x=>[x.kind,x.number,x.events.map(e=>refKey(e.ref))]),
        g.flatMap(x=>x.events.map(e=>refKey(e.ref))),events.map(e=>refKey(e.ref)),
        filtered,detail,methodPrefix(t,selected)];
    })()""")
    groups,grouped,original,filtered,detail,prefix=result
    assert grouped==original
    assert groups[1]==['decision',1,['3:message','3:4','4:4']]
    assert groups[2][0]=='context' and groups[3][0]=='observations'
    assert 'Decision 1' in filtered and 'Tool error' in filtered and 'Decision 2' not in filtered
    assert 'data-ref="4:4"' in detail and 'Open returned observation' in detail
    assert 'unknown handle' not in detail and 'unknown handle' not in prefix
    assert 'Later context' not in prefix


@needs_node
def test_trajectory_display_escapes_untrusted_text_and_preserves_exact_record(tmp_path):
    html=run_js(tmp_path, """(() => {
      const e=methodEvents([{source:'agent',message:'## Findings\\n\\n**NiO** and `<img src=x onerror=attack()>`\\n\\n![remote](https://example.invalid/pixel)'}])[0];
      return methodEventBody(e);
    })()""")
    assert '<h4>Findings</h4>' in html and '<strong>NiO</strong>' in html
    assert '<img' not in html and '<script' not in html
    assert '&lt;img' in html and 'Exact recorded text' in html


@needs_node
def test_trace_search_and_status_do_not_fabricate_scientific_pass(tmp_path):
    html,statuses=run_js(tmp_path, """(() => {
      const t=[{source:'agent',calls:[{tool:'refine',call_index:0,command:'{"candidates":["NiO"]}',output:'result',exit_code:0}]},
        {source:'agent',calls:[{tool:'compare',call_index:1,command:'{}',output:'{"ok":false,"error":"axes"}'}]}];
      return [methodTree(t,null,{traceQuery:'NiO'}),methodEvents(t).map(methodExecution)];
    })()""")
    assert 'Decision 1' in html and 'Decision 2' not in html
    assert statuses==[{'label':'Exit 0','error':False},{'label':'Tool error','error':True}]
    assert 'scientific pass' not in html.lower()


@needs_node
def test_failed_refinement_is_visible_even_when_the_command_exited_zero(tmp_path):
    statuses = run_js(tmp_path, """methodEvents([{source:'agent',calls:[
      {tool:'refine',call_index:0,output:'Refinement failed: Pawley timed out\\n[exit 0]',exit_code:0},
      {tool:'refine',call_index:1,output:'',outcome:'failure'},
      {tool:'refine',call_index:2,output:'Convergence does not establish phase identity.',outcome:'success'}
    ]}]).map(methodExecution)""")
    assert statuses == [{'label':'Refinement failed','error':True},
                        {'label':'Execution failed','error':True},
                        {'label':'Result recorded','error':False}]


@needs_node
def test_prepared_claim_evidence_is_snapshot_scoped_and_uses_recorded_results(tmp_path):
    result = run_js(tmp_path, """(() => {
      const trace=Array.from({length:62},()=>({source:'agent',calls:[]}));
      trace[4].calls=[{call_index:1,tool:'exec_command',command:'brief',output:'Measurement: Cu test\\nProfile caveat: recorded caveat <img src=x>'}];
      trace[16].calls=[{call_index:14,tool:'write_stdin',output:'Stage rietveld: Rwp 7.21%\\n  A: 12.34 +- 0.56 wt%'}];
      trace[21].calls=[{call_index:19,tool:'exec_command',command:'"quantitative": "Accuracy guess 3-5%"',output:'analysis.json written'}];
      trace[61].message='Accuracy ±3–5% per phase.\\nMicroabsorption causes residuals.';
      const M=methodState(CLAIM_EVIDENCE_SNAPSHOT);M.data={trace};
      const before=JSON.stringify(M.draft);
      return {rows:methodClaimEvidence(trace,CLAIM_EVIDENCE_SNAPSHOT,'accuracy').map(x=>({turn:x.turn,excerpt:x.excerpt})),
        other:methodClaimEvidence(trace,'other','accuracy'),html:methodClaimPanel(trace,CLAIM_EVIDENCE_SNAPSHOT),
        unchanged:before===JSON.stringify(M.draft)};
    })()""")
    assert result["other"] == [] and result["unchanged"]
    assert result["rows"][0]["excerpt"].startswith("Measurement: Cu test")
    assert "12.34 +- 0.56 wt%" in result["html"] and "38.03" not in result["html"]
    assert "Accuracy guess" in result["rows"][4]["excerpt"]
    assert "Agent claim" in result["html"]
    assert "Record unavailable" in result["html"]
    assert "<img" not in result["html"] and "&lt;img" in result["html"]
    assert 'data-method-evidence="4:1"' in result["html"]
    assert 'data-act="method-error" data-ref="21:19"' in result["html"]


@needs_node
def test_inline_claim_citations_keep_prior_evidence_boundary(tmp_path):
    result = run_js(tmp_path, """(() => {
      const trace=Array.from({length:62},()=>({source:'agent',calls:[]}));
      trace[4].calls=[{call_index:1,tool:'exec_command',output:'Profile caveat: proxy'}];
      trace[39].calls=[{call_index:38,tool:'exec_command',output:'43.1847: diff=-7'}];
      trace[61].message='Microabsorption causes residuals.';
      const M=methodState(CLAIM_EVIDENCE_SNAPSHOT);M.data={trace};M.draft.earliest_error={turn_index:21,call_index:19};
      const before=JSON.stringify(M.draft), html=methodClaimPanel(trace,CLAIM_EVIDENCE_SNAPSHOT);
      return {html,unchanged:before===JSON.stringify(M.draft)};
    })()""")
    assert result["unchanged"]
    assert 'data-method-evidence="4:1"  >' in result["html"]
    assert 'data-method-evidence="39:38"  disabled>' in result["html"]
    assert "not eligible as prior evidence" in result["html"]


@needs_node
def test_shared_claim_note_and_citations_survive_blur_and_enter_review_request(tmp_path):
    result = run_js(tmp_path, f"""(() => {{
      S.ep={{digest:'test'}};view=()=>({{}});render=()=>{{}};scheduleMethodSave=()=>{{}};
      const M=methodState('test');M.data={{trace:{TRACE}}};
      for(const field of ['note','proposed_repair']) {{
        const target={{dataset:{{method:field}},value:field+' expert text'}};
        listeners.input({{target}});listeners.change({{target}});
      }}
      const target={{dataset:{{methodEvidence:'0:message'}},checked:true}};
      listeners.change({{target}});listeners.change({{target}});
      M.draft.verdict='pass';
      return methodRequest(M,'test');
    }})()""")
    assert result["note"] == "note expert text"
    assert result["proposed_repair"] == "proposed_repair expert text"
    assert result["evidence"] == [{"turn_index": 0, "call_index": None}]


@needs_node
def test_c5_panel_keeps_unknown_distinct_and_escapes_review_text(tmp_path):
    result = run_js(tmp_path, f'''(() => {{
      S.me='synthetic-rater'; const M=methodState('test');
      M.data={{trace:{TRACE},c5:{{rule:'Test or acknowledge',clause:'rule',input_sha256:'hash',reviews:[{{assessment:{{verdict:'cannot_assess',rival:'<img src=x>',note:'<script>bad</script>',evidence:[{{turn_index:3,call_index:null}}]}},created_at_utc:'now'}}]}}}};
      return c5Panel({{digest:'test'}});
    }})()''')
    assert 'Not applicable' in result and 'Cannot assess' in result
    assert 'excluded from training rewards' in result
    assert '<script>bad' not in result and '&lt;script&gt;bad' in result
    assert 'data-ref="3:message"' in result


@needs_node
def test_giwaxs_evidence_labels_name_measured_data_and_reductions(tmp_path):
    result = run_js(tmp_path, """(() => {
      const artifacts={'profile:masked_qr_coverage':{coordinate:{axis:'qr'}}};
      return ['evidence:raw','evidence:mask','evidence:geometry','evidence:map:acquisition_masked','evidence:profile:masked_qr_coverage','evidence:receipt:x']
        .map(k=>giwaxsLabel(k,artifacts));
    })()""")
    assert result == ["Detector image", "Detector mask", "Calibration", "Reciprocal map · acquisition_masked",
                      "qr profile · masked_qr_coverage", "receipt:x"]


@needs_node
def test_giwaxs_palette_filter_and_legend_share_stops_and_asinh_bounds(tmp_path):
    import re
    clipped, full, defs, stops = run_js(tmp_path, """(() => {
      S.ep={digest:'g'};
      const data={display_intensity_bounds:[-100,1000],display_stride:3,shape:[2048,2048],summary:{}};
      const clipped=giwaxsLegend(data); view('g').giwaxsClip=false;
      return [clipped, giwaxsLegend(data), giwaxsDefs(), GI_STOPS];
    })()""")
    assert f"linear-gradient(to right,{','.join(stops)})" in clipped
    channels = re.findall(r'tableValues="([^"]+)"', defs)
    expected = [" ".join(f"{int(h[1 + 2 * i:3 + 2 * i], 16) / 255:.4f}" for h in stops) for i in range(3)]
    assert channels == expected and 'color-interpolation-filters="sRGB"' in defs and "feFuncA" not in defs
    assert "≤ -100" in clipped and "≥ 1,000" in clipped and "not clipped" in clipped
    assert "≤" not in full and ">-100<" in full and ">1,000<" in full


@needs_node
def test_giwaxs_detector_view_keeps_native_pixel_coordinates_for_mask_editing(tmp_path):
    color, gray, mask = run_js(tmp_path, """(() => {
      S.ep={digest:'g'}; view('g').giDraft={tool:'transform',mask_rectangles:[{row_min:10,row_max:19,column_min:5,column_max:9}]};
      const data={image:'data:image/png;base64,',shape:[100,200],summary:{}};
      const color=giwaxsImage(data,'evidence:raw'); S.giwaxsPalette='gray';
      const gray=giwaxsImage(data,'evidence:raw'); S.giwaxsPalette='color';
      return [color, gray, giwaxsImage({...data,summary:{mask_convention:'Nonzero pixels are masked.'}},'evidence:mask')];
    })()""")
    assert '<image width="200" height="100" preserveAspectRatio="none"' in color
    assert 'data-gi-detector="100,200"' in color and '<rect x="5" y="10" width="5" height="10"' in color
    assert 'filter="url(#gi-palette)"' in color
    assert 'filter="url(#gi-palette)"' not in gray and 'filter="url(#gi-palette)"' not in mask


@needs_node
def test_giwaxs_parameters_put_runtime_and_hashes_only_in_the_exact_receipt(tmp_path):
    html = run_js(tmp_path, """(() => giwaxsParams('profile:p',{parameters:{label:'p',mode:'coverage_aware',requested_roi:[0.5,1.5],
      processing_numpy:'2.5.4',usable_support:{bounding_extent:[-10.5,58.15],contiguous_runs:2}},warnings:['pyFAI warning'],runtime:{numpy:'2.5.4'}},'selected'))()""")
    readable, exact = html.split("<details", 1)
    assert "Average covered cells only" in readable and "0.5 to 1.5" in readable
    assert "Usable support · bounding extent" in readable and "pyFAI warning" in readable
    assert "processing" not in readable and "processing_numpy" in exact


@needs_node
def test_giwaxs_opening_reads_run_together_and_a_failed_packet_stays_unloaded(tmp_path):
    started, fresh, loaded, adopted, error, after, corrections = run_js(tmp_path, """(async () => {
      const started=[]; let release; const gate=new Promise(r=>release=r);
      call=async(name)=>{started.push(name); await gate; return name==='review' ? {case_id:'c',files:{}} : {items:[]};};
      methodState('g').data={reviews:[]};
      const opening=openGiwaxs('g'); await new Promise(r=>setTimeout(r,0)); const before=[...started]; release();
      const fresh=await opening, loaded=S.loaded, adopted=Array.isArray(view('g').giCorrections);
      S.loaded=null;
      call=async(name)=>{if(name==='review') throw new Error('Packet integrity check failed'); return {items:[{digest:'x',status:'completed'}]};};
      methodState('h').data={reviews:[]};
      let error=''; try { await openGiwaxs('h'); } catch(e) { error=e.message; }
      return [before, fresh, loaded, adopted, error, S.loaded, view('h').giCorrections ?? null];
    })()""")
    assert sorted(started) == ["giwaxsCorrections", "review"] and fresh is True and loaded == "g" and adopted
    assert error == "Packet integrity check failed" and after is None and corrections is None


@needs_node
def test_giwaxs_calibration_checks_show_unresolved_findings_for_the_original_acquisition(tmp_path):
    missing, line, panel, calibration_query, raw_query = run_js(tmp_path, """(() => {
      const audit = {sha256: 'a'.repeat(64), file: 'calibration-audit.json', report: {schema_version: 1, kind: 'giwaxs_calibration_audit',
        packet_sha256: 'p'.repeat(64), created_at_utc: '2026-11-04T12:00:00Z', author: 'audit-agent', provenance: 'automated_diagnostic',
        summary: 'Supplied geometry <b>matches</b> the notebook.', inputs: {'evidence:geometry': 'g'.repeat(64)},
        sources: {notebook: {file: 'notebook.ipynb', sha256: 'n'.repeat(64)}},
        checks: [{id: 'c1', title: 'Calibrant fit', status: 'MISSING_EVIDENCE', observed: 'No calibrant <script>x</script> image.', evidence: ['folder listing'], next_step: 'Calibrant image and ring fit.'},
                 {id: 'c2', title: 'PONI matches notebook', status: 'PASS', observed: 'Same distance.', evidence: [], next_step: null}],
        scientific_qualified: false, training_approved: false}};
      S.ep = {digest: 'g', files: {}, artifacts: {}, case: {context: {}, unknowns: []}, calibration_audit: null};
      const missing = giwaxsContext(S.ep);
      S.ep.calibration_audit = audit;
      const line = giwaxsContext(S.ep);
      const V = view('g'); V.giCorrections = [{digest: 'c1', status: 'completed', evidence: {artifacts: {}, files: {}}}]; V.giBranch = 'c1';
      V.giwaxsFile = 'review:calibration'; V.giwaxsData = {key: 'review:calibration', file: 'calibration-audit.json', sha256: audit.sha256, calibration_audit: audit, text: JSON.stringify(audit.report)};
      const panel = giwaxsPanel(S.ep);
      call = (name, params, opts) => opts.query;
      return [missing, line, panel, giwaxsRequest('g', 'review:calibration'), giwaxsRequest('g', 'evidence:raw')];
    })()""")
    assert "Calibration not checked." in missing and "Calibration checks</button>" not in missing
    assert "1 of 2 automated checks unresolved" in line and 'data-file="review:calibration"' in line and "%" not in line
    assert "Automated check · added after this trajectory" in panel and "not to alternative geometry" in panel
    assert "The selected correction branch does not change it." in panel and "The agent did not have this report." in panel
    unresolved, settled = panel.index("Calibrant fit"), panel.index("Passed and not applicable · 1")
    assert unresolved < settled < panel.index("PONI matches notebook")
    assert "Evidence needed:</b> Calibrant image and ring fit." in panel
    assert "&lt;script&gt;" in panel and "<script>" not in panel and "&lt;b&gt;matches&lt;/b&gt;" in panel
    assert 'class="giwaxs-text"' not in panel and "Download report" in panel and "calibrated" not in panel.lower().replace("calibration", "")
    assert "correction" not in calibration_query and raw_query["correction"] == "c1"


SOURCE_REVIEW_SETUP = """
  const store={}; localStorage={getItem:k=>store[k] ?? null,setItem:(k,v)=>{store[k]=String(v);},removeItem:k=>{delete store[k];}};
  render=()=>{}; timingCheckpoint=()=>{}; let tick=0;
  timingField=d=>({timing:{snapshot:d,review_id:'r1',active_seconds:++tick}});
  const audit=sha=>({sha256:sha,file:'reviews/calibration-audit.json',report:{packet_sha256:'p'.repeat(64),summary:'s',inputs:{},
    sources:{notebook:{file:'src/notebook.ipynb',sha256:'n'.repeat(64)},'<b>si</b>':{file:'src/SI <x>.pdf',sha256:'s'.repeat(64)}},
    checks:[{id:'c1',title:'Calibrant fit',status:'MISSING_EVIDENCE',observed:'No calibrant image.',evidence:['listing']}]}});
  const A=audit('a'.repeat(64)), B=audit('b'.repeat(64));
  S.me='owner'; S.ep={digest:'g',files:{},artifacts:{},case:{context:{},unknowns:[]},calibration_audit:A,calibration_reviews:[]};
  let V=view('g'); V.giwaxsFile='review:calibration'; V.giwaxsData={file:'reviews/calibration-audit.json',calibration_audit:A};
  const edit=(field,value)=>listeners.input({target:{dataset:{giCal:field},type:field==='reviewed_scope'?'checkbox':'text',value,checked:value}});
"""


@needs_node
def test_giwaxs_source_review_requires_explicit_scope_retries_exactly_and_stays_with_its_report(tmp_path):
    out = run_js(tmp_path, "(async () => {" + SOURCE_REVIEW_SETUP + """
      const sent=[]; let answer=async()=>{throw httpError('Network down',undefined);};
      call=async(name,params,opts)=>{sent.push([name,JSON.parse(JSON.stringify(opts?.body ?? opts?.query ?? null))]);return answer(name);};
      const blank=giwaxsPanel(S.ep);
      await saveCalibrationReview(); const empty=V.giCalError;
      edit('decision','accept_reproduction'); edit('note','  Deposited data reproduce under the supplied geometry.  ');
      await saveCalibrationReview(); const unchecked=V.giCalError, blocked=sent.length;
      edit('reviewed_scope',true);
      await saveCalibrationReview(); const lost=V.giCalPending, lostError=V.giCalError;
      edit('note','edited after the lost answer');
      delete S.views.g; restoreGiwaxsWorkspace('g'); V=view('g'); V.giwaxsFile='review:calibration'; V.giwaxsData={calibration_audit:A};
      const restored=V.giCalPending, restoredNote=V.giCal.note, pendingPanel=giwaxsPanel(S.ep);
      const saved={...lost,principal_id:'owner',created_at_utc:'2026-11-04T12:00:00Z',scope:'deposited_geometry_method_review'};
      answer=async(name)=>name==='postGiwaxsCalibrationReview' ? saved : name==='giwaxsCalibrationReviews' ? {audit:B,items:[saved]} : {calibration_audit:B};
      await saveCalibrationReview(); await new Promise(r=>setTimeout(r,0));
      const after=giwaxsPanel(S.ep), draft={...V.giCal};
      S.ep.calibration_reviews=[saved]; localStorage.setItem('phaseeval.method-draft.owner.g.workspace',JSON.stringify({calibrationPending:lost}));
      restoreGiwaxsWorkspace('g');
      return {blank,empty,unchecked,blocked,lost,lostError,restored,restoredNote,pendingPanel,sent,after,
        audit:S.ep.calibration_audit.sha256,shown:V.giwaxsData.calibration_audit.sha256,draft,resolved:V.giCalPending};
    })()""")
    blank = out["blank"]
    assert blank.index("<h4>Source review</h4>") < blank.index("Unresolved · 1")
    assert "deposited raw data and supplied geometry as source assumptions for method review" in blank
    assert "does not establish calibration accuracy or a material interpretation" in blank
    assert "does not permit evals or training" in blank and blank.count("Mask alternatives") == 1
    assert "> Accept source reproduction</label>" in blank and "I reviewed the source evidence and this scope." in blank
    assert "Unresolved automated checks: 1." in blank and "No decision for this report." in blank
    assert "checked>" not in blank and "data-method" not in blank and "approved" not in blank.lower()
    assert out["empty"] == "Not saved. Choose a decision for the report on screen."
    assert out["unchecked"] == "Not saved. Confirm the limited scope before accepting." and out["blocked"] == 0
    lost = out["lost"]
    assert lost["submission_id"].startswith("ui-") and lost["supersedes"] is None and lost["audit_sha256"] == "a" * 64
    assert lost["decision"] == "accept_reproduction" and lost["reviewed_scope"] is True
    assert lost["note"] == "Deposited data reproduce under the supplied geometry." and lost["timing"]["active_seconds"] == 1
    assert "Retry sends the same decision, note and timing." in out["lostError"]
    assert out["restored"] == lost and out["restoredNote"].strip() == lost["note"]
    assert "Retry pending decision" in out["pendingPanel"] and "<fieldset disabled>" in out["pendingPanel"]
    posts = [body for name, body in out["sent"] if name == "postGiwaxsCalibrationReview"]
    assert posts == [lost, lost] and ["giwaxsCalibrationReviews", None] in out["sent"]
    # The acceptance names report A. Report B arrived with the refresh, so B has no decision yet.
    assert out["audit"] == "b" * 64 and out["shown"] == "b" * 64
    after = out["after"]
    assert "No decision for this report." in after and "Saved for this report" not in after
    assert "Older report aaaaaaaaaaaa · Source reproduction accepted; evals and training remain on hold." in after
    assert "checked>" not in after and out["draft"]["decision"] == "" and out["draft"]["reviewed_scope"] is False
    assert out["resolved"] is None


@needs_node
def test_giwaxs_source_review_refusals_keep_the_note_and_sign_out_leaves_the_next_reviewer_alone(tmp_path):
    out = run_js(tmp_path, "(async () => {" + SOURCE_REVIEW_SETUP + """
      call=async()=>{throw httpError('Calibration evidence changed. Reload and review the current report.',409);};
      giwaxsPanel(S.ep); edit('decision','cannot_assess'); edit('note','Need the calibrant image.');
      await saveCalibrationReview();
      const refused={pending:V.giCalPending,error:V.giCalError,note:V.giCal.note,panel:giwaxsPanel(S.ep)};
      V.giCalStale=''; call=async()=>{throw httpError(JSON.stringify([{msg:'Value error, Explain your source-review decision.'}]),422);};
      await saveCalibrationReview(); const invalid=[V.giCalError,V.giCalPending];
      let release; call=()=>new Promise(r=>release=r);
      const saving=saveCalibrationReview(); await new Promise(r=>setTimeout(r,0));
      S.me='other'; delete S.views.g; release({}); await saving;
      return {refused,invalid,keys:Object.keys(store),owner:JSON.parse(store['phaseeval.method-draft.owner.g.workspace']).calibrationPending};
    })()""")
    refused = out["refused"]
    assert refused["pending"] is None and refused["note"] == "Need the calibrant image."
    assert refused["error"] == "Not saved. Calibration evidence changed. Reload and review the current report."
    assert 'data-act="gi-src-reload"' in refused["panel"] and 'data-act="gi-src-save" disabled>' in refused["panel"]
    assert "Saved for this report" not in refused["panel"]
    assert out["invalid"] == ["Not saved. Explain your source-review decision.", None]
    assert out["keys"] == ["phaseeval.method-draft.owner.g.workspace"]
    assert out["owner"]["decision"] == "cannot_assess" and out["owner"]["note"] == "Need the calibrant image."


@needs_node
def test_giwaxs_report_sources_download_bound_to_the_visible_report_with_escaped_names(tmp_path):
    out = run_js(tmp_path, "(async () => {" + SOURCE_REVIEW_SETUP + """
      const links=[], sent=[]; setTimeout=()=>0; URL={createObjectURL:()=>'blob:x',revokeObjectURL(){}};
      document.createElement=()=>{const a={click(){},remove(){}};links.push(a);return a;}; document.body={appendChild(){}};
      call=async(name,params,opts)=>{sent.push([name,opts.query ?? null,opts.raw]);return 'bytes';};
      V.giCorrections=[{digest:'c1',status:'completed',evidence:{artifacts:{},files:{}}}]; V.giBranch='c1';
      const panel=giwaxsPanel(S.ep);
      await downloadCalibrationSource('<b>si</b>'); await downloadGiwaxs(); await downloadCalibrationReview();
      return {panel,sent,names:links.map(a=>a.download)};
    })()""")
    panel = out["panel"]
    assert 'data-act="gi-src-download" data-source="&lt;b&gt;si&lt;/b&gt;"' in panel and "<b>si</b>" not in panel
    assert "src/SI &lt;x&gt;.pdf" in panel and 'data-source="notebook"' in panel
    source, report, record = out["sent"]
    assert source == ["giwaxsEvidence", {"key": "review:calibration:source:<b>si</b>", "download": True, "audit_sha256": "a" * 64}, True]
    assert report == ["giwaxsEvidence", {"key": "review:calibration", "download": True, "audit_sha256": "a" * 64}, True]
    assert record == ["giwaxsCalibrationReviews", None, True]
    assert out["names"] == ["SI <x>.pdf", "calibration-audit.json", "giwaxs-source-review-g.json"]


@needs_node
def test_giwaxs_orientation_text_follows_pygix_with_row_zero_at_the_top(tmp_path):
    # phaseeval.giwaxs.ORIENTATION: the native transform puts +qz upward for orientation 3 (row 0 at top).
    table, context, form = run_js(tmp_path, """(() => {
      S.ep = {digest: 'g', files: {}, artifacts: {}, case: {context: {}, unknowns: [], acquisition: {incident_angle: 0.07, sample_orientation: 3, tilt_angle: 0}}};
      view('g').giDraft = {tool: 'transform', label: 'x', rationale: '', mask_policy: 'supplied', mask_rectangles: [], incident_angle: '0.07', sample_orientation: '3', tilt_angle: '0', distance_scale: '1'};
      return [GI_ORIENTATION, giwaxsContext(S.ep), giwaxsWorkspace(S.ep)];
    })()""")
    assert table == {"1": "horizontal plane, +qz downward", "2": "vertical plane, +qz leftward",
                     "3": "horizontal plane, +qz upward", "4": "vertical plane, +qz rightward"}
    assert "3 · horizontal plane, +qz upward (pygix convention at zero sample tilt, for the raw detector image with row 0 at the top, not verified physical mounting)" in context
    assert "top to bottom" not in context and "bottom to top" not in context
    assert '<option value="3" selected>3 · horizontal plane, +qz upward</option>' in form
    assert 'aria-label="Sample orientation (pygix, before sample tilt)"' in form


@needs_node
def test_giwaxs_late_answers_never_replace_newer_state(tmp_path):
    shown, stale, loaded = run_js(tmp_path, """(async () => {
      S.ep={digest:'g'}; render=()=>{}; const gates=[];
      call=(name,params,opts)=>new Promise(r=>gates.push([opts.query?.clip,r]));
      view('g').giwaxsClip=true; const first=loadGiwaxsFile('evidence:raw');
      view('g').giwaxsClip=false; const second=loadGiwaxsFile('evidence:raw');
      gates[1][1]({clip:false}); await second; gates[0][1]({clip:true}); await first;
      const shown=view('g').giwaxsData.clip;
      let release; const gate=new Promise(r=>release=r);
      call=async()=>{await gate; return {items:[]};}; methodState('h').data={reviews:[]}; S.loaded=null;
      const opening=openGiwaxs('h'); S.epoch+=1; release();
      let stale=false; try { await opening; } catch(e) { stale=Boolean(e.stale); }
      return [shown, stale, S.loaded];
    })()""")
    assert shown is False and stale is True and loaded is None
