"""AR038 phase 1: installed-package paths, slim install, Ref type drift, explicit fence feedback."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from step_rl import paths
from step_rl.ops import doctor
from step_rl.txn import (
    Claim,
    Contract,
    Created,
    Exists,
    Key,
    Outcome,
    Ref,
    Scope,
    Settle,
    Updated,
    Write,
    WriteFence,
    is_fence_block,
    run_transaction,
)
from step_rl.txn.contract import mismatches
from step_rl.txn.fence import HEADER

ORIGIN = "http://app.local"
FAST = Settle(timeout=0.3, interval=0.02)
REPO = Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.run(coro)


# -- paths: an installed package never treats site-packages as a repository -------------


def test_checkout_paths_point_into_the_repository(monkeypatch):
    monkeypatch.delenv("STEP_RL_HOME", raising=False)
    assert paths.source_root() == REPO
    assert paths.data_dir() == REPO / "outputs"
    assert paths.results_dir() == REPO / "docs" / "results"


def test_installed_package_uses_a_user_data_dir_and_skips_repo_checks(monkeypatch, tmp_path):
    monkeypatch.delenv("STEP_RL_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(paths, "source_root", lambda: None)
    monkeypatch.setattr(doctor, "source_root", lambda: None)
    assert paths.data_dir() == tmp_path / "step-rl"
    assert paths.results_dir() is None
    assert doctor.check_outputs().status == "ok" and (tmp_path / "step-rl").is_dir()
    privacy = doctor.check_privacy()
    assert privacy.status == "ok" and "skipped" in privacy.detail
    assert doctor.install_hint("studio").endswith('"step-rl[studio]"')


def test_step_rl_home_overrides_everything(monkeypatch, tmp_path):
    monkeypatch.setenv("STEP_RL_HOME", str(tmp_path / "home"))
    assert paths.data_dir() == tmp_path / "home"


def test_doctor_default_checks_need_no_training_stack():
    names = {c.name for c in doctor.run_checks(privacy=False)}
    assert "torch" not in " ".join(names) and "gpu" not in names
    assert {"txn core", "studio deps", "data dir"} <= names


# -- slim install: the core runs with zero third-party packages ---------------------------

SLIM = """
import sys
for name in ("playwright", "fastapi", "uvicorn", "pydantic", "yaml", "torch", "numpy"):
    sys.modules[name] = None
import contextlib, io, json
from step_rl.cli import main
import step_rl.txn
out = io.StringIO()
with contextlib.redirect_stdout(out):
    doctor_code = main(["doctor", "--json", "--no-privacy"])
err = io.StringIO()
with contextlib.redirect_stderr(err):
    studio_code = main(["studio"])
print(json.dumps({"doctor": doctor_code, "checks": json.loads(out.getvalue()),
                  "studio": studio_code, "hint": err.getvalue()}))
"""


def test_slim_install_doctor_passes_and_extras_explain_themselves(tmp_path):
    proc = subprocess.run([sys.executable, "-c", SLIM], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", timeout=120, env={**__import__("os").environ, "STEP_RL_HOME": str(tmp_path)})
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout.strip().splitlines()[-1])
    checks = {c["name"]: c["status"] for c in report["checks"]}
    assert report["doctor"] == 0
    assert checks["txn core"] == "ok" and checks["studio deps"] == "warn" and checks["playwright"] == "warn"
    assert report["studio"] == 3 and "[studio]" in report["hint"]


def test_pyproject_base_install_has_no_dependencies():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert "dependencies = []" in text
    for extra in ("browser = [", "studio = [", "train = [", "dev = ["):
        assert extra in text


def test_doctor_only_asks_for_what_the_studio_extra_installs(monkeypatch):
    """A hint must be satisfiable: installing ``[studio]`` has to turn the check green."""

    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    studio = text.split("studio = [", 1)[1].split("]", 1)[0].lower()
    for module in doctor.EXTRAS["studio"]:
        assert module in studio, f"doctor requires {module} but the [studio] extra does not install it"
    # and the Studio app itself imports without anything outside that extra
    code = "import sys; sys.modules['yaml']=None; sys.modules['torch']=None; import step_rl.console.app"
    pytest_ok = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120)
    assert pytest_ok.returncode == 0, pytest_ok.stderr[-400:]
    installed = {"fastapi", "uvicorn", "pydantic"}
    monkeypatch.setattr(doctor, "_module", lambda name: (name in installed, "x"))
    assert doctor.check_studio().status == "ok"


# -- hand-off artefacts hold live cookies and real records: keep them out of version control ---


def test_privacy_scan_flags_a_committed_browser_session(tmp_path):
    from step_rl.ops.privacy import scan

    fake = {"cookies": [{"name": "sid", "value": "abc", "domain": "app.local"}], "origins": []}  # privacy: allow
    (tmp_path / "state.json").write_text(json.dumps(fake, indent=1), encoding="utf-8")
    (tmp_path / "empty.json").write_text(json.dumps({"cookies": [], "origins": []}), encoding="utf-8")
    kinds = {(f.path, f.kind) for f in scan(tmp_path, terms=[])}
    assert ("state.json", "browser-session") in kinds
    assert not any(path == "empty.json" for path, _ in kinds)


def test_gitignore_keeps_sessions_and_recordings_out():
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    for pattern in ("*.session.json", "*.recording.json", "handoffs/"):
        assert pattern in ignore


def test_session_and_recording_files_are_owner_only_on_posix(tmp_path):
    import os

    from step_rl.ops.txn_tools import _owner_only

    target = tmp_path / "x.session.json"
    target.write_text("{}", encoding="utf-8")
    _owner_only(target)
    _owner_only(tmp_path / "missing.json")  # never raises
    if os.name == "posix":
        assert (target.stat().st_mode & 0o077) == 0


# -- Ref type drift: "3" from a form vs 3 from an API ---------------------------------------


def test_key_equals_values_with_the_same_text_but_not_booleans():
    assert Key("3") == 3 and Key("3") == "3" and Key("3") != 4
    assert Key("1") != True  # noqa: E712
    assert hash(Key("3")) == hash("3")


def numeric_world():
    return {
        "items": {"3": {"id": 3, "name": "alpha", "status": "open"}},
        "notes": {"n1": {"id": "n1", "item": 3, "text": "old"}},
    }


def test_a_numeric_foreign_key_matches_a_text_binding():
    before = numeric_world()
    after = numeric_world()
    after["items"]["3"]["status"] = "closed"
    after["notes"]["n2"] = {"id": "n2", "item": 3, "text": "done"}
    item = Ref("item")
    contract = Contract("close", require=[Exists("items", {"name": "alpha"}, bind="item")],
                        effects=[Updated("items", {"id": item}, {"status": "closed"}),
                                 Created("notes", {"item": item, "text": "done"})],
                        scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})])
    bindings = contract.bindings(before)
    assert bindings == {"item": "3"}
    verdict = contract.verify(before, after, bindings)
    assert verdict.ok, verdict.violations
    # the old note on the same item is watched (in scope), not silently foreign
    after["notes"]["n1"]["text"] = "edited"
    assert {(v.pk, v.kind) for v in contract.verify(before, after, bindings).violations} == {("n1", "collateral")}


def test_a_literal_type_mismatch_is_called_out_instead_of_silently_refusing():
    snapshot = {"items": {"a": {"id": "a", "name": "alpha", "owner": "7"}}}
    contract = Contract("x", require=[Exists("items", {"name": "alpha", "owner": 7}, bind="it")], effects=[])
    refusal = contract.check_preconditions(snapshot)
    assert refusal and "same text, different type" in refusal[0].detail and "closest: a" in refusal[0].detail
    assert mismatches({"owner": "7"}, {"owner": 7}) == [
        "owner: expected 7 (int), got '7' (str) - same text, different type: declare the value as the system reports it"]


def test_pinned_contract_resolves_an_ambiguous_target_to_the_chosen_record():
    snapshot = {"items": {"a": {"id": "a", "name": "alpha"}, "b": {"id": "b", "name": "alpha"}}}
    contract = Contract("x", require=[Exists("items", {"name": "alpha"}, bind="it")], effects=[])
    assert contract.check_preconditions(snapshot)
    pinned = contract.pinned({"it": "b"})
    assert not pinned.check_preconditions(snapshot) and pinned.bindings(snapshot) == {"it": "b"}
    assert pinned.pinned({"other": "x"}).require == pinned.require
    assert contract.pinned({"it": "zzz"}).check_preconditions(snapshot)


# -- WriteFence: explicit feedback, JSON for scripts, a page for forms ------------------------


class Request:
    def __init__(self, method, url, headers=None, resource_type="document"):
        self.method, self.url, self.headers, self.resource_type = method, url, headers or {}, resource_type


class Route:
    def __init__(self, request):
        self.request = request
        self.forwarded = False
        self.fulfilled = None

    async def fallback(self):
        self.forwarded = True

    async def fulfill(self, **kw):
        self.fulfilled = kw


def armed_fence(**kw) -> WriteFence:
    fence = WriteFence(ORIGIN, **kw)
    fence.arm([Write("/items/{item}/update/")], {"item": "7"})
    return fence


def test_blocked_fetch_gets_json_409_with_header_and_no_retry():
    fence = armed_fence()
    route = Route(Request("POST", f"{ORIGIN}/items/9/update/", resource_type="fetch"))
    run(fence._handle(route))
    sent = route.fulfilled
    assert not route.forwarded and sent["status"] == 409 and sent["content_type"] == "application/json"
    assert sent["headers"][HEADER] == "blocked" and "not a write" in sent["headers"][f"{HEADER}-Reason"]
    body = json.loads(sent["body"])
    assert body["error"] == "write_blocked" and body["retry"] is False and body["path"] == "/items/9/update/"
    assert "Do not retry" in body["message"]


def test_json_is_chosen_by_content_type_or_accept_header():
    from step_rl.txn.fence import wants_json

    assert wants_json(Request("POST", "x", {"Content-Type": "application/json"}))
    assert wants_json(Request("POST", "x", {"Accept": "application/json"}))
    assert not wants_json(Request("POST", "x", {"Accept": "text/html,application/json"}))
    assert not wants_json(Request("POST", "x"))


def test_blocked_form_post_gets_a_readable_page_marked_for_agents():
    fence = armed_fence()
    route = Route(Request("POST", f"{ORIGIN}/items/7/update/<b>"))
    run(fence._handle(route))
    sent = route.fulfilled
    assert sent["status"] == 409 and sent["content_type"].startswith("text/html")
    assert "<meta name='step-rl-fence' content='blocked'>" in sent["body"]
    assert "&lt;b&gt;" in sent["body"] and "<b>" not in sent["body"].split("<p><b>")[1].split("</b>")[0]
    assert "请不要重试" in sent["body"]


def test_is_fence_block_reads_the_header():
    class Response:
        def __init__(self, headers):
            self.headers = headers

    assert is_fence_block(Response({"x-step-rl-fence": "blocked"}))
    assert not is_fence_block(Response({})) and not is_fence_block(None)


def test_drain_hands_each_block_to_the_agent_exactly_once_and_listeners_see_all():
    seen = []
    fence = armed_fence(on_event=seen.append)
    fence.decide("POST", f"{ORIGIN}/items/7/update/")
    fence.decide("POST", f"{ORIGIN}/items/7/update/")
    first = fence.drain()
    assert len(first) == 1 and "WRITE BLOCKED" in first[0] and "budget" in first[0]
    assert fence.drain() == []
    fence.decide("DELETE", f"{ORIGIN}/items/7/")
    assert len(fence.drain()) == 1
    assert [e.allowed for e in seen] == [True, False, False]
    assert fence.allowance == {"POST /items/7/update/": 0}


def test_a_broken_listener_never_breaks_the_fence():
    def boom(_event):
        raise RuntimeError("inspector went away")

    fence = armed_fence(on_event=boom)
    assert fence.decide("POST", f"{ORIGIN}/items/7/update/")[0]


def test_transaction_streams_fence_events_and_detaches_its_listener():
    state = {"items": {"7": {"id": "7", "name": "alpha", "status": "open"}}}
    fence = WriteFence(ORIGIN)
    events = []

    async def read():
        return json.loads(json.dumps(state))

    async def executor(bindings):
        fence.decide("POST", f"{ORIGIN}/items/8/update/")
        assert fence.decide("POST", f"{ORIGIN}/items/{bindings['item']}/update/")[0]
        state["items"]["7"]["status"] = "closed"
        return Claim(True, " | ".join(fence.drain()))

    contract = Contract("close", require=[Exists("items", {"name": "alpha"}, bind="item")],
                        effects=[Updated("items", {"id": Ref("item")}, {"status": "closed"})],
                        writes=[Write("/items/{item}/update/")])
    result = run(run_transaction(contract, executor, read, settle=FAST, fence=fence, on_event=events.append))
    assert result.outcome is Outcome.COMMITTED
    fence_events = [e for e in events if e["type"] == "fence"]
    assert [e["allowed"] for e in fence_events] == [False, True]
    assert any(e["type"] == "fence_armed" and e["allowance"] == {"POST /items/7/update/": 1} for e in events)
    assert "WRITE BLOCKED" in result.attempts[0].claim.detail
    assert fence.listeners == []


# -- the whole transaction core stays domain-free and standard-library only ----------------


def test_every_txn_module_is_domain_free():
    import re

    folder = Path(paths.PACKAGE) / "txn"
    for module in folder.glob("*.py"):
        source = module.read_text(encoding="utf-8").lower()
        for word in ("cart", "ticket", "order", "product", "shop", "desk"):
            assert not re.search(rf"\b{word}s?\b", source), (module.name, word)
