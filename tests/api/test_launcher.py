"""The click-and-run launcher (src/phaseeval/launcher.py) as a user runs it: a real server process on a
free port over the bundled demo, signed in through the one-time nonce, stopped by Ctrl+C."""

from __future__ import annotations

import argparse
import builtins
import json
import os
import signal
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from phaseeval import launcher

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("rule", ["all_blind_saved", "per_attempt"])
def test_blind_reveal_configuration(tmp_path, rule):
    config = tmp_path / "phaseeval.toml"
    config.write_text('schema_version = "phaseeval-launcher.v1"\n')
    assert launcher.LaunchConfig.load(config).blind_reveal == "all_blind_saved"
    config.write_text(config.read_text() + f'blind_reveal = "{rule}"\n')
    assert launcher.LaunchConfig.load(config).blind_reveal == rule
    config.write_text(config.read_text().replace(rule, "invalid"))
    with pytest.raises(SystemExit, match="blind_reveal"):
        launcher.LaunchConfig.load(config)


def test_giwaxs_config_defaults_and_absolute_paths(tmp_path):
    config = tmp_path / "phaseeval.toml"
    config.write_text('schema_version = "phaseeval-launcher.v1"\n')
    loaded = launcher.LaunchConfig.load(config)
    assert loaded.giwaxs_socket == loaded.giwaxs_owner_file == "none"
    config.write_text(config.read_text() + f'giwaxs_socket = "{tmp_path}/giwaxs.sock"\n'
                      f'giwaxs_owner_file = "{tmp_path}/owner.json"\n')
    loaded = launcher.LaunchConfig.load(config)
    assert loaded.giwaxs_socket == tmp_path / "giwaxs.sock"
    assert loaded.giwaxs_owner_file == tmp_path / "owner.json"


@pytest.mark.parametrize("settings", [
    'giwaxs_socket = "/private/giwaxs.sock"',
    'giwaxs_owner_file = "/private/owner.json"',
    'giwaxs_socket = "relative.sock"\ngiwaxs_owner_file = "/private/owner.json"',
    'giwaxs_socket = "/private/giwaxs.sock"\ngiwaxs_owner_file = "relative.json"',
    'giwaxs_socket = ""\ngiwaxs_owner_file = ""',
])
def test_giwaxs_config_rejects_partial_or_relative_paths(tmp_path, settings):
    config = tmp_path / "phaseeval.toml"
    config.write_text('schema_version = "phaseeval-launcher.v1"\n' + settings + '\n')
    with pytest.raises(SystemExit, match="giwaxs_"):
        launcher.LaunchConfig.load(config)


@pytest.mark.parametrize("configured,inherited", [(False, False), (False, True), (True, True)])
def test_giwaxs_config_applies_before_app_import_and_preserves_external_defaults(tmp_path, monkeypatch, configured, inherited):
    env = dict(os.environ)
    expected = {}
    for name in ("PHASEEVAL_GIWAXS_SOCKET", "PHASEEVAL_GIWAXS_OWNER_FILE"):
        env.pop(name, None)
        if inherited:
            env[name] = expected[name] = str(tmp_path / name)
    monkeypatch.setattr(os, "environ", env)
    config = tmp_path / "phaseeval.toml"
    config.write_text('schema_version = "phaseeval-launcher.v1"\nbgmn = "none"\n'
                      f'store = "{tmp_path}/store"\ndataset = "{tmp_path}/dataset"\n'
                      f'state_dir = "{tmp_path}/state"\n')
    if configured:
        config.write_text(config.read_text() + f'giwaxs_socket = "{tmp_path}/giwaxs.sock"\n'
                          f'giwaxs_owner_file = "{tmp_path}/owner.json"\n')
        expected = {"PHASEEVAL_GIWAXS_SOCKET": str(tmp_path / "giwaxs.sock"),
                    "PHASEEVAL_GIWAXS_OWNER_FILE": str(tmp_path / "owner.json")}
    monkeypatch.setattr(launcher, "running_instance", lambda _: None)
    monkeypatch.setattr(launcher, "bgmn_dir", lambda _: None)
    monkeypatch.setattr(launcher, "session_tokens", lambda _: launcher.Session(tmp_path / "principals.json", {}, ()))
    real_import = builtins.__import__

    def before_app_import(name, *args, **kwargs):
        if name == "phaseeval.api.app":
            assert {key: value for key, value in os.environ.items() if key.startswith("PHASEEVAL_GIWAXS_")} == expected
            raise RuntimeError("checked before app import")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", before_app_import)
    with pytest.raises(RuntimeError, match="checked before app import"):
        launcher.serve(launcher.LaunchConfig.load(config), argparse.Namespace())


@pytest.mark.parametrize("tracker", ["mlflow", "langfuse"])
def test_native_tracker_settings_survive_launcher_config(tmp_path, monkeypatch, tracker):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    config = tmp_path / "phaseeval.toml"
    config.write_text('schema_version = "phaseeval-launcher.v1"\nbgmn = "none"\n'
                      f'store = "{tmp_path}/store"\ndataset = "{tmp_path}/dataset"\n'
                      f'state_dir = "{tmp_path}/state"\n')
    key = f"PHASEEVAL_{tracker.upper()}_SOCKET"
    monkeypatch.delenv(key, raising=False)
    assert getattr(launcher.LaunchConfig.load(config), f"{tracker}_socket") == "none"
    config.write_text(config.read_text() + f'{tracker}_socket = "relative.sock"\n')
    with pytest.raises(SystemExit, match=f"{tracker}_socket"):
        launcher.LaunchConfig.load(config)
    config.write_text(config.read_text().replace("relative.sock", f"{tmp_path}/{tracker}.sock"))
    monkeypatch.setattr(launcher, "running_instance", lambda _: None)
    monkeypatch.setattr(launcher, "bgmn_dir", lambda _: None)
    monkeypatch.setattr(launcher, "session_tokens", lambda _: launcher.Session(tmp_path / "principals.json", {}, ()))
    real_import = builtins.__import__

    def before_app_import(name, *args, **kwargs):
        if name == "phaseeval.api.app":
            assert os.environ[key] == str(tmp_path / f"{tracker}.sock")
            raise RuntimeError("checked before app import")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", before_app_import)
    with pytest.raises(RuntimeError, match="checked before app import"):
        launcher.serve(launcher.LaunchConfig.load(config), argparse.Namespace())


def _call(url: str, *, token: str | None = None, body: dict | None = None, headers: dict | None = None, full: bool = False):
    sent = dict(headers or {})
    if token:
        sent["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    if data is not None:
        sent["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=sent, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return (response.status, response.read(), response.headers) if full else (response.status, response.read())
    except urllib.error.HTTPError as exc:
        return (exc.code, exc.read(), exc.headers) if full else (exc.code, exc.read())


def _cookie(headers) -> str:
    """name=value of the session cookie a response set."""
    return headers["Set-Cookie"].split(";", 1)[0]


def _launch(config: Path, *extra: str) -> subprocess.Popen:
    # An inherited AXA_WORKBENCH_LOCAL_OWNER must not open the admin routes without a token (CR23).
    env = {**os.environ, "PYTHONPATH": str(REPO / "src"), "AXA_WORKBENCH_LOCAL_OWNER": "1"}
    return subprocess.Popen(
        [sys.executable, "-m", "phaseeval.launcher", "--config", str(config), "--no-browser", *extra],
        cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    state = tmp_path_factory.mktemp("phaseeval-state")
    config = state / "phaseeval.toml"
    config.write_text(
        'schema_version = "phaseeval-launcher.v1"\nport = 0\nstore = "demo"\ndataset = "demo"\n'
        f'tokens = "generate"\nbgmn = "none"\nstate_dir = "{state.as_posix()}"\n'
    )
    process = _launch(config)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"the launcher exited: {process.stdout.read()}")
        recorded = launcher.running_instance(state)
        if recorded:
            break
        time.sleep(0.5)
    else:
        process.kill()
        pytest.fail("the launcher did not come up within 180 s")
    tokens = {pid: (state / "session" / f"{pid}.token").read_text().strip() for pid in ("owner", "owner-rater")}
    yield {"base": f"http://127.0.0.1:{recorded['port']}", "port": recorded["port"], "tokens": tokens,
           "state": state, "config": config, "process": process}
    if process.poll() is None:
        process.kill()


def test_pages_and_health_load(served):
    for path in ("/api/health", "/dashboard", "/workbench", "/launcher"):
        assert _call(served["base"] + path)[0] == 200, path
    for path in ("/workbench", "/workbench/assets/workbench.js"):
        with urllib.request.urlopen(served["base"] + path) as response:
            assert response.headers["Cache-Control"] == "no-cache"


def test_auth_refuses_no_token_and_keeps_raters_off_admin_routes(served):
    base, tokens = served["base"], served["tokens"]
    assert _call(base + "/api/attempts/dashboard")[0] == 401
    assert _call(base + "/api/attempts/queue")[0] == 401
    assert _call(base + "/api/attempts/dashboard", token=tokens["owner-rater"])[0] == 403
    assert _call(base + "/api/attempts/dashboard", token=tokens["owner"])[0] == 200
    status, body = _call(base + "/api/attempts/queue", token=tokens["owner-rater"])
    assert status == 200 and len(json.loads(body)["items"]) == 6  # the six public demo answers


def test_scorecard_is_admin_only(served):
    base, tokens = served["base"], served["tokens"]
    if _call(base + "/scorecard")[0] == 404:
        pytest.skip("the scorecard (ovn/eval-scorecard) is not merged into this branch yet")
    assert _call(base + "/scorecard")[0] == 200
    assert _call(base + "/api/attempts/scorecard")[0] == 401
    assert _call(base + "/api/attempts/scorecard", token=tokens["owner-rater"])[0] == 403
    assert _call(base + "/api/attempts/scorecard", token=tokens["owner"])[0] == 200


def test_refit_is_off_without_bgmn(served):
    status, body = _call(served["base"] + "/api/capabilities", token=served["tokens"]["owner-rater"])
    refit = json.loads(body)["refit"]
    assert status == 200 and refit["available"] is False and "Profex-BGMN" in refit["note"]


def test_nonce_signs_in_once(served):
    base, tokens = served["base"], served["tokens"]
    assert _call(base + "/api/launcher/nonce", body={})[0] == 401
    assert _call(base + "/api/launcher/nonce", body={}, token=tokens["owner-rater"])[0] == 401
    status, body = _call(base + "/api/launcher/nonce", body={}, token=tokens["owner"])
    nonce = json.loads(body)["nonce"]
    assert status == 200
    status, body, headers = _call(base + "/api/launcher/exchange", body={"nonce": nonce}, full=True)
    assert status == 200
    landing = "/scorecard" if _call(base + "/scorecard")[0] == 200 else "/dashboard"
    answer = json.loads(body)
    assert answer["next"] == landing and set(answer) == {"next", "user"}
    assert tokens["owner"].encode() not in body and tokens["owner-rater"].encode() not in body  # no bearer reaches a browser
    cookie = headers["Set-Cookie"].lower()
    assert cookie.startswith(f"phaseeval_session_{served['port']}=") and "httponly" in cookie and "samesite=strict" in cookie
    assert _call(base + "/api/launcher/exchange", body={"nonce": nonce})[0] == 403  # spent
    assert _call(base + "/api/launcher/exchange", body={"nonce": "x" * 43})[0] == 403


def test_exchange_refuses_another_origin(served):
    base, tokens = served["base"], served["tokens"]
    nonce = json.loads(_call(base + "/api/launcher/nonce", body={}, token=tokens["owner"])[1])["nonce"]
    refused = _call(base + "/api/launcher/exchange", body={"nonce": nonce}, headers={"Origin": "http://evil.example"})
    assert refused[0] == 403


def test_signed_in_browser_sessions_survive_in_every_tab_until_sign_out(served):
    base, tokens = served["base"], served["tokens"]
    nonce = json.loads(_call(base + "/api/launcher/nonce", body={}, token=tokens["owner"])[1])["nonce"]
    cookie = _cookie(_call(base + "/api/launcher/exchange", body={"nonce": nonce}, full=True)[2])
    tab = {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"}
    for _ in range(2):  # any number of tabs send the same cookie
        status, body = _call(base + "/api/launcher/user-session", headers=tab)
        assert status == 200 and json.loads(body)["user"]["id"] == "owner"
        assert tokens["owner"].encode() not in body
    assert (state_file := served["state"] / f"user-sessions-{served['port']}.json").is_file()
    assert oct(state_file.stat().st_mode & 0o777) == "0o600" and cookie.split("=", 1)[1].encode() not in state_file.read_bytes()
    assert _call(base + "/api/launcher/logout", body={}, headers={**tab, "Origin": "http://127.0.0.1:3000"})[0] == 403
    logout = _call(base + "/api/launcher/logout", body={}, headers={**tab, "Origin": base}, full=True)
    assert logout[0] == 200
    signed_out_tab = {**tab, "Cookie": _cookie(logout[2])}
    assert _call(base + "/api/launcher/user-session", headers=signed_out_tab)[0] == 401
    assert _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers={**tab, "Origin": base})[0] == 401  # no silent re-sign-in


def test_review_session_answers_a_signed_in_browser_only(served):
    base, tokens = served["base"], served["tokens"]
    nonce = json.loads(_call(base + "/api/launcher/nonce", body={}, token=tokens["owner"])[1])["nonce"]
    cookie = _cookie(_call(base + "/api/launcher/exchange", body={"nonce": nonce}, full=True)[2])
    headers = {"Origin": base, "Cookie": cookie}
    assert _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers={"Origin": base})[0] == 401
    for _ in range(2):
        status, body = _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers=headers)
        assert status == 200 and json.loads(body) == {"token": tokens["owner-rater"]}
    assert _call(base + "/api/attempts/queue", headers={"Origin": base})[0] == 401  # a browser without the cookie
    assert _call(base + "/api/attempts/queue", headers={"Origin": base}, token=tokens["owner"])[0] == 401  # nor a browser bearer
    review = {**headers, "X-PhaseEval-Mode": "review"}
    assert json.loads(_call(base + "/api/attempts/whoami", headers=review)[1])["principal_id"] == "owner-rater"
    assert _call(base + "/api/attempts/dashboard", headers=review)[0] == 403
    assert _call(base + "/api/attempts/dashboard", headers=headers)[0] == 200
    assert _call(base + "/api/attempts/dashboard", token=json.loads(body)["token"])[0] == 403
    assert _call(base + "/api/launcher/nonce", body={}, headers=headers)[0] == 401
    for origin in ("http://evil.example", "http://127.0.0.1:3000", "null", ""):
        assert _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers={**headers, "Origin": origin})[0] == 403
    assert _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers={"Cookie": cookie})[0] == 403
    assert _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers={**headers, "Cookie": f"phaseeval_session_{served['port']}=expired"})[0] == 401
    assert _call(base + launcher.REVIEW_SESSION_PATH, body={}, headers={**headers, "Host": "evil.example"})[0] == 403


def test_second_launch_reuses_the_running_server(served):
    second = _launch(served["config"])
    output, _ = second.communicate(timeout=120)
    assert second.returncode == 0
    assert f"already running on http://127.0.0.1:{served['port']}" in output
    assert launcher.running_instance(served["state"])["port"] == served["port"]


@pytest.mark.parametrize("source", [None, {"root": "/another/checkout"},
                                   launcher.SOURCE_IDENTITY | {"source_sha256": "0" * 64}])
def test_running_instance_refuses_unknown_or_different_source(tmp_path, monkeypatch, source):
    (tmp_path / "instance.json").write_text(json.dumps({"instance": "live", "port": 18899}))
    answer = {"instance": "live"}
    if source is not None:
        answer["source"] = source
    monkeypatch.setattr(launcher, "_request", lambda _: answer)
    with pytest.raises(SystemExit, match="source.*different state_dir"):
        launcher.running_instance(tmp_path)


def test_launcher_and_workbench_share_source_identity(served):
    from phaseeval.source_version import SOURCE_IDENTITY

    base = served["base"]
    instance = json.loads(_call(base + "/api/launcher/instance")[1])
    capabilities = json.loads(_call(base + "/api/capabilities", token=served["tokens"]["owner"])[1])
    assert instance["source"] == capabilities["source"] == SOURCE_IDENTITY
    assert instance["source"]["root"] == str(REPO)
    assert len(instance["source"]["source_sha256"]) == 64


def test_another_checkout_cannot_reuse_or_change_the_live_session(served, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(REPO / "src", other / "src", ignore=shutil.ignore_patterns("__pycache__"))
    (other / "launcher").mkdir()
    shutil.copyfile(REPO / "launcher/run.py", other / "launcher/run.py")
    files = [served["state"] / "instance.json", served["state"] / "session/owner.token"]
    before = [path.read_bytes() for path in files]
    result = subprocess.run([sys.executable, str(other / "launcher/run.py"), "--config", str(served["config"]),
                             "--no-browser"], cwd=other, capture_output=True, text=True, timeout=60,
                            env={**os.environ, "PYTHONPATH": str(REPO / "src")})
    assert result.returncode != 0
    assert "different or unknown source" in result.stderr
    assert [path.read_bytes() for path in files] == before
    assert _call(served["base"] + "/api/capabilities", token=served["tokens"]["owner"])[0] == 200


def test_selected_application_preserves_synthetic_analysis_and_training_hold(served):
    base, owner, rater = served["base"], served["tokens"]["owner"], served["tokens"]["owner-rater"]
    api = base + "/api/attempts/gixrd"

    def owner_call(path, body=None, status=200):
        code, raw = _call(api + path, token=owner, body=body)
        assert code == status, raw
        return json.loads(raw)

    measurement = owner_call("/synthetic-example", {}, 201)["digest"]
    attempt = owner_call(f"/{measurement}/attempts", {"request_id": "launcher-pilot"}, 201)
    saved = owner_call(f"/{measurement}/attempts/{attempt['digest']}")
    assert saved["attempt"]["actor"]["principal_id"] == "owner"
    result_hash = saved["attempt"]["result_sha256"]
    assert owner_call(f"/{measurement}/attempts/{attempt['digest']}") == saved
    task = {"stage": "film_decision", "title": "Synthetic launcher pilot", "question": "Identify the film and process outcome.",
            "context": "Synthetic engineering fixture only.",
            "film_context": {"chemistry": "Synthetic", "intended_process_target": "Synthetic phase",
                             "substrate_material": "Synthetic substrate", "substrate_orientation": None},
            "review_provenance": {"source_license": "Synthetic fixture", "study": "Synthetic launcher pilot",
                                  "exposure_history": [], "task_version": "synthetic-v1", "source_packet_sha256": "d" * 64}}
    owner_call(f"/{measurement}/tasks/pilot", task, 201)
    assert owner_call(f"/{measurement}/tasks")["items"][0]["status"] == "no_key"
    for path in (f"/{measurement}/tasks", "/comparisons/missing", "/effort", "/training/corrections/export"):
        body = {} if path.endswith("export") else None
        assert _call(api + path, body=body)[0] == 401
        assert _call(api + path, token=rater, body=body)[0] == 403
    assert owner_call("/comparisons/missing", status=404)
    assert owner_call("/effort")["schema_version"] == "gixrd-effort-summary.v4"
    held = owner_call("/training/corrections/export", {}, 403)
    assert "approved correction selection" in held["detail"]
    for path, body in (("/training/qualify-synthetic", {"comparison_id": "missing", "registration_sha256": "0" * 64,
                                                     "cell_id": "missing"}),
                       ("/training/reset", {}), ("/training/missing/step", {}), ("/training/missing/finish", {})):
        assert _call(api + path, token=owner, body=body)[0] in (404, 422)
    assert owner_call(f"/{measurement}/attempts/{attempt['digest']}")["attempt"]["result_sha256"] == result_hash


def test_a_sign_in_survives_a_restart_and_ends_at_expiry(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from phaseeval.api import user_session

    base = "http://127.0.0.1:18828"
    session = launcher.Session(tmp_path / "principals.json", {"owner": "admin", "owner-rater": "rater"}, ())

    def server(sessions=None):
        app = FastAPI()
        nonces = launcher.Nonces()
        sessions = sessions or launcher.user_sessions(18828, tmp_path)
        app.include_router(launcher.launcher_router(session, nonces, "test", 18828, lambda: "/workbench", sessions))
        return TestClient(app, base_url=base, client=("127.0.0.1", 12345)), nonces

    client, nonces = server()
    headers = {"Origin": base}
    assert client.post(launcher.REVIEW_SESSION_PATH, headers=headers).status_code == 401  # no sign-in yet
    assert client.post("/api/launcher/exchange", json={"nonce": nonces.mint()}).status_code == 200
    restored = client.post(launcher.REVIEW_SESSION_PATH, headers=headers)
    assert restored.status_code == 200 and restored.headers["cache-control"] == "no-store"
    restarted, _ = server()
    restarted.cookies = client.cookies  # the same browser after the server restarted
    session.tokens["owner-rater"] = "new-rater"
    assert restarted.post(launcher.REVIEW_SESSION_PATH, headers=headers).json() == {"token": "new-rater"}
    assert restarted.get(user_session.SESSION_PATH).json()["user"]["id"] == "owner"
    later = launcher.user_sessions(18828, tmp_path)
    expired, _ = server(user_session.UserSessions(
        later.path, host=later.host, port=later.port, owner_id=later.owner_id, review_id=later.review_id,
        display_name=later.display_name, clock=lambda: user_session.time.time() + user_session.SESSION_TTL + 1,
    ))
    expired.cookies = client.cookies
    assert expired.get(user_session.SESSION_PATH).status_code == 401
    assert expired.post(launcher.REVIEW_SESSION_PATH, headers=headers).status_code == 401


def test_review_session_rejects_remote_clients(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    session = launcher.Session(tmp_path / "principals.json", {"owner": "admin", "owner-rater": "rater"}, ())
    app.include_router(launcher.launcher_router(session, launcher.Nonces(), "test", 18828, lambda: "/workbench"))
    client = TestClient(app, base_url="http://127.0.0.1:18828", client=("192.0.2.1", 12345))
    assert client.post(launcher.REVIEW_SESSION_PATH, headers={"Origin": "http://127.0.0.1:18828"}).status_code == 403
    assert client.post("/api/launcher/exchange", json={"nonce": "x" * 43}).status_code == 403
    assert client.get("/api/launcher/user-session").status_code == 403


@pytest.mark.skipif(os.name == "nt", reason="Ctrl+C is a console event on Windows, not SIGINT to a pipe child")
def test_ctrl_c_stops_cleanly(served):
    process, state = served["process"], served["state"]
    process.send_signal(signal.SIGINT)
    assert process.wait(timeout=60) == 0
    assert not (state / "instance.json").exists()
    assert not any((state / "session").iterdir())  # this run's tokens are gone


def test_auto_bgmn_download_failure_leaves_refit_off(monkeypatch, tmp_path):
    from phaseeval.refinement.bgmn import installer

    def offline(self, force=False):
        raise RuntimeError("offline")

    monkeypatch.setattr(launcher, "bgmn_candidates", lambda: [])
    monkeypatch.setattr(launcher, "BGMN_HOME", tmp_path / "bgmn")
    monkeypatch.setattr(installer.BGMNInstaller, "install", offline)
    assert launcher.bgmn_dir("auto") is None


def test_bgmn_none_never_downloads(monkeypatch):
    from phaseeval.refinement.bgmn import installer

    monkeypatch.setattr(installer.BGMNInstaller, "install", lambda *_, **__: pytest.fail("downloaded BGMN"))
    assert launcher.bgmn_dir("none") is None


def test_an_arm64_mac_downloads_the_arm64_bgmn(monkeypatch):
    from phaseeval.refinement.bgmn import installer

    monkeypatch.setattr(installer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(installer.platform, "machine", lambda: "arm64")
    assert installer.BGMNInstaller().download_url().endswith("/bgmnwin_Darwin_m1.zip")


@pytest.mark.parametrize("reviewer", [None, "rater-a"])
def test_a_reviewer_launcher_serves_the_owners_demo_data_with_its_own_session_state(tmp_path, monkeypatch, reviewer):
    tokens = tmp_path / "tokens"
    tokens.mkdir()
    (tokens / "principals.json").write_text(json.dumps({"schema_version": "axa.api_principals.v1", "principals": [
        {"principal_id": "rater-a", "principal_type": "user", "roles": ["rater"], "credential_sha256": "3" * 64}]}))
    config = tmp_path / "phaseeval.toml"
    config.write_text('schema_version = "phaseeval-launcher.v1"\nbgmn = "none"\nstore = "demo"\ndataset = "demo"\n'
                      f'tokens = "{tokens}"\nstate_dir = "{tmp_path}/state"\n')
    seen = {}
    monkeypatch.setattr(launcher, "running_instance", lambda state: seen.setdefault("instance_state", state) and None)
    monkeypatch.setattr(launcher, "demo_paths", lambda state: (seen.setdefault("demo_state", state) / "demo/store", state / "demo/dataset"))
    monkeypatch.setattr(launcher, "bgmn_dir", lambda _: None)
    monkeypatch.setattr(launcher, "session_tokens", lambda _: launcher.Session(tokens / "principals.json", {}, ()))
    for key in ("AXA_API_PRINCIPALS_FILE", "AXA_WORKBENCH_ROOT", "AXA_WORKBENCH_DATASET", "AXA_BGMN_DIR"):
        monkeypatch.setenv(key, "unset")
    real_import = builtins.__import__

    def before_app_import(name, *args, **kwargs):
        if name == "phaseeval.api.app":
            seen["store"] = os.environ["AXA_WORKBENCH_ROOT"]
            raise RuntimeError("checked before app import")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", before_app_import)
    with pytest.raises(RuntimeError, match="checked before app import"):
        launcher.serve(launcher.LaunchConfig.load(config), argparse.Namespace(reviewer=reviewer))
    state = tmp_path / "state"
    assert seen["demo_state"] == state and seen["store"] == str(state / "demo/store")  # one demo store for owner and reviewer
    assert seen["instance_state"] == (state / "reviewer-rater-a" if reviewer else state)  # separate instance and session state
