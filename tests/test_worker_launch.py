"""
The process boundary. REQ-013 clause 3 proven where it actually has to hold,
plus T-04-10.

RESEARCH Open Question 1 was decided in the plan and is enforced here: the
scraper is an ORCHESTRATOR-LAUNCHED SUBPROCESS per job batch -- not a second
NSSM service, not a long-poll daemon. That choice is what makes the isolation
mechanical rather than procedural: the environment is BUILT for the child at
spawn time from an allowlist, so nothing can leak by default. Scrubbing a
long-lived daemon's inherited environment is the same job done in the direction
where forgetting one name is a silent failure.

The load-bearing test in this file is `test_the_child_observes_none_of_a_deliberately_polluted_parent_env`.
Everything about the boundary can look right in a unit test of `build_worker_env`
and still be wrong at the seam -- `env=None` inherits, and `env=None` is what you
get by omitting one keyword argument. So the parent process is genuinely
polluted with every marker family and the CHILD is asked what it can see.

Startup order is asserted too, twice and in two different ways: structurally
(the calls appear in the required order in the source) and behaviourally (a
smuggled marker kills the worker before it parses its job spec). 03-05 shipped
an assembly that was nearly built-but-unwired, and a module tested in isolation
looks identical to a wired one in a green suite.
"""

from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys

import pytest

from config import settings
from research.identity import IdentityIsolationViolation
from research.worker_launch import (
    ALLOWED_ENV,
    WorkerFailed,
    build_worker_env,
    launch_scrape_job,
)

REPO_ROOT = settings.REPO_ROOT
WORKER_MAIN = REPO_ROOT / "worker_scraper" / "__main__.py"

#: One name from every family `research.identity` knows about, so the boundary
#: test fails if ANY family stops being filtered rather than only the first.
POLLUTION = {
    "ZERNIO_API_KEY": "zk_live_boundary",
    "TIKTOK_ACCESS_TOKEN": "tt_boundary",
    "META_PAGE_TOKEN": "meta_boundary",
    "SUPABASE_SERVICE_KEY": "sb_boundary",
    "SUPABASE_DB_URL": "postgresql://boundary",
    "ANTHROPIC_API_KEY": "sk-ant-boundary",
    "DATABASE_URL": "postgresql://boundary",
    "HIGGSFIELD_API_KEY": "hf_boundary",
    "TELEGRAM_BOT_TOKEN": "tg_boundary",
}


@pytest.fixture()
def polluted_parent(monkeypatch):
    """Pollute THIS process, because the seam is what is under test."""
    for key, value in POLLUTION.items():
        monkeypatch.setenv(key, value)
    return POLLUTION


# ---------------------------------------------------------------------------
# 1. The seam -- a genuinely polluted parent, a child that sees none of it
# ---------------------------------------------------------------------------


def test_the_child_observes_none_of_a_deliberately_polluted_parent_env(
    polluted_parent,
):
    envelope = launch_scrape_job({"job": "env-echo"}, timeout_s=180)

    assert envelope["status"] == "ok"
    observed = set(envelope["results"]["env_keys"])
    leaked = observed & set(polluted_parent)
    assert not leaked, (
        f"the worker subprocess inherited orchestrator credentials: {sorted(leaked)}"
    )
    # And the negative control: the child must have reported a REAL environment,
    # not an empty list that would make the assertion above pass vacuously.
    assert "PYTHONIOENCODING" in observed
    assert len(observed) >= 3


def test_the_child_reports_only_env_KEYS_never_values(polluted_parent):
    """
    The echo job exists for this test and would be a credential exfiltration
    path if it echoed values -- into the launcher's stdout, and from there into
    whatever logs it.
    """
    envelope = launch_scrape_job({"job": "env-echo"}, timeout_s=180)
    blob = json.dumps(envelope)
    for value in polluted_parent.values():
        assert value not in blob


def test_the_worker_environment_is_built_by_allowlist_not_by_scrubbing(
    polluted_parent,
):
    env = build_worker_env({})
    assert not set(env) & set(polluted_parent)
    unexpected = set(env) - set(ALLOWED_ENV)
    assert not unexpected, (
        f"build_worker_env produced names outside its own allowlist: "
        f"{sorted(unexpected)} -- the allowlist has stopped being the source of "
        "truth for what the child can see"
    )
    # The child has to be able to run at all.
    assert env["PYTHONPATH"] == str(REPO_ROOT)
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_the_launcher_refuses_a_spec_that_smuggles_a_marker_into_the_env():
    """
    The CREDENTIAL-MARKER layer, and the name is chosen so it still reaches it.

    This used to pass `ZERNIO_API_KEY`. Once `SPEC_ENV_PREFIX` became enforced
    (04 review WR-06) that name is refused one step earlier, for a different
    reason, and this test would have gone on passing while no longer exercising
    the control it is named after. `SCRAPER_ZERNIO_API_KEY` clears the prefix
    gate and must still be refused by the marker check -- which is what makes
    the two layers independent rather than one layer with a spare.
    """
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        build_worker_env({"env": {"SCRAPER_ZERNIO_API_KEY": "x"}})
    assert excinfo.value.reason == "credential_marker_in_env"


@pytest.mark.parametrize(
    "name", ["PATH", "PYTHONPATH", "COMSPEC", "SystemRoot", "ZERNIO_API_KEY"]
)
def test_a_spec_cannot_set_a_name_outside_the_scraper_prefix(name):
    """
    04 review WR-06. `SPEC_ENV_PREFIX` was declared, documented and never checked.

    A spec could therefore set or override `PATH`, `PYTHONPATH`, `COMSPEC` or
    `SystemRoot` -- every value the allowlist deliberately constructs -- subject
    only to `assert_no_publishing_token_in_env`, which matches credential-ish
    NAMES and would not blink at `PATH`. A hijacked `PATH` undoes the whole
    isolation argument: the worker resolves its interpreter and its browser
    binaries through it.

    Latent rather than live -- `_build_spec` never sets `env` -- so this is the
    hole closed before something walks through it, not an incident.
    """
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        build_worker_env({"env": {name: "C:\\evil"}})
    assert excinfo.value.reason == "spec_env_outside_prefix"
    assert name in str(excinfo.value)


def test_the_prefix_refusal_does_not_swallow_the_constructed_values():
    """
    Negative control on the refusal: a legitimate spec still gets a working env.

    A prefix check that refused everything would satisfy the test above and
    leave the worker unable to start.
    """
    env = build_worker_env({"env": {"SCRAPER_LOCALE": "en-GB"}})
    assert env["SCRAPER_LOCALE"] == "en-GB"
    assert env["PYTHONPATH"] == str(REPO_ROOT)
    assert env["PATH"]


def test_a_spec_declared_scraper_variable_does_pass_through():
    """Negative control: the allowlist must not be a wall against everything."""
    env = build_worker_env({"env": {"SCRAPER_LOCALE": "en-US"}})
    assert env["SCRAPER_LOCALE"] == "en-US"


# ---------------------------------------------------------------------------
# 2. Defence in depth -- the worker re-checks what it was handed
# ---------------------------------------------------------------------------


def _spawn_worker(env: dict[str, str], spec: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - absolute interpreter, shell=False
        [sys.executable, "-m", "worker_scraper"],
        input=spec,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(REPO_ROOT),
        env=env,
        shell=False,
        timeout=180,
    )


def test_a_marker_smuggled_into_the_allowlist_kills_the_worker_at_startup():
    """
    The launcher builds the environment and the worker re-checks it. They are
    two pieces of code that can drift apart, and the worker is the one holding
    the browser -- so it does not take the launcher's word for it.
    """
    env = build_worker_env({})
    env["ZERNIO_API_KEY"] = "smuggled"

    completed = _spawn_worker(env, json.dumps({"job": "probe"}))

    assert completed.returncode != 0
    assert "IdentityIsolationViolation" in completed.stderr
    assert "ZERNIO_API_KEY" in completed.stderr
    assert "smuggled" not in completed.stderr, (
        "the worker printed the smuggled VALUE while refusing it"
    )
    assert completed.stdout.strip() == "", (
        "a refusing worker still wrote to stdout -- stdout is the result "
        "channel and a consumer would try to parse this"
    )


def test_the_identity_check_runs_BEFORE_the_job_spec_is_parsed():
    """
    Behavioural half of the ordering assertion. Handed both a poisoned
    environment and an unparseable spec, the worker must complain about the
    ENVIRONMENT: anything else means it did work before establishing that it
    was allowed to.
    """
    env = build_worker_env({})
    env["ANTHROPIC_API_KEY"] = "smuggled"

    completed = _spawn_worker(env, "this is not json")

    assert "IdentityIsolationViolation" in completed.stderr
    assert "spec" not in completed.stderr.lower().split("identity")[0]


def test_the_startup_order_is_what_the_source_actually_says():
    """
    Structural half. A behavioural test can be satisfied by luck of exception
    ordering; this reads the source and asserts the three startup calls appear
    in the required sequence.
    """
    tree = ast.parse(WORKER_MAIN.read_text(encoding="utf-8"), filename=str(WORKER_MAIN))
    dispatch = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_dispatch"
    )
    calls = []
    for node in ast.walk(dispatch):
        if isinstance(node, ast.Call):
            func = node.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr
                if isinstance(func, ast.Attribute)
                else None
            )
            if name:
                calls.append((node.lineno, node.col_offset, name))
    ordered = [name for _line, _col, name in sorted(calls)]

    required = [
        "assert_no_publishing_token_in_env",
        "ensure_nodriver_importable",
        "_read_spec",
        "throwaway_profile",
        # The spec's identifiers are read INSIDE the throwaway_profile call, so
        # this also pins that the profile is opened knowing what to scan for.
        "_spec_identifiers",
    ]
    positions = []
    for name in required:
        assert name in ordered, f"{name} is not called in _dispatch at all"
        positions.append(ordered.index(name))
    assert positions == sorted(positions), (
        f"startup calls are out of order: {ordered}. Required sequence: {required}"
    )


def test_the_profile_is_opened_with_the_identifiers_from_the_spec():
    """
    T-04-12's second clause, wired at the seam the worker actually uses.

    Structural, because the behavioural end of this needs a browser that logs
    into a business account -- which is the thing that must never happen. What
    IS checkable without one: `throwaway_profile` is called with
    `identifiers=` fed from the spec, and `throwaway_profile` refuses to be
    called without it (`tests/test_research_identity.py`).

    Mutation-verified: changing the call to `throwaway_profile()` turns this
    red -- and also turns the whole worker red, because the parameter has no
    default.
    """
    tree = ast.parse(WORKER_MAIN.read_text(encoding="utf-8"), filename=str(WORKER_MAIN))
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) == "throwaway_profile"
    )
    keywords = {kw.arg: kw.value for kw in call.keywords}
    assert "identifiers" in keywords, (
        "the worker opens a throwaway profile without telling it what to scan "
        "for -- clause 2's identifier half is unwired"
    )
    source = keywords["identifiers"]
    assert isinstance(source, ast.Call), ast.dump(source)
    assert getattr(source.func, "id", None) == "_spec_identifiers"


def test_the_worker_ignores_a_non_string_in_the_identifier_list():
    """
    `str(None)` would put the needle `"none"` into a byte-substring scan over a
    whole browser profile. That matches somewhere in almost any binary, so
    coercing rather than dropping would turn clause 2 into a guaranteed false
    positive -- and a check that always fires is a check everyone turns off.
    """
    from worker_scraper.__main__ import _spec_identifiers

    assert _spec_identifiers({"publishing_identifiers": ["@brand", None, 7, "  "]}) == (
        "@brand",
    )
    assert _spec_identifiers({}) == ()
    assert _spec_identifiers({"publishing_identifiers": "@brand"}) == ()


# ---------------------------------------------------------------------------
# 3. The stdout contract
# ---------------------------------------------------------------------------


def test_a_spec_goes_in_on_stdin_and_an_envelope_comes_back_on_stdout():
    envelope = launch_scrape_job({"job": "probe"}, timeout_s=180)
    assert envelope["job"] == "probe"
    assert envelope["status"] == "ok"
    assert "fetched_at" in envelope
    assert envelope["results"]["nodriver_importable"] is True


def test_the_spec_travels_on_stdin_never_on_argv():
    """
    The spec carries the residential proxy URL, credentials and all. An argv is
    visible to every process on the machine through the process list; a pipe is
    not. This is asserted against the launcher's own source because the
    consequence of getting it wrong is invisible at runtime.
    """
    source = (REPO_ROOT / "research" / "worker_launch.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "run":
            keywords = {kw.arg for kw in node.keywords}
            assert "input" in keywords, (
                "subprocess.run is called without input= -- the job spec is not "
                "going in on stdin"
            )
            assert "env" in keywords, "subprocess.run is called without env="
            assert "shell" in keywords, "subprocess.run is called without shell="


def test_malformed_worker_stdout_raises_rather_than_being_half_parsed():
    with pytest.raises(WorkerFailed) as excinfo:
        launch_scrape_job(
            {"job": "probe"},
            timeout_s=60,
            command=[sys.executable, "-c", "print('definitely not json')"],
        )
    assert "stdout" in str(excinfo.value).lower()


def test_an_envelope_missing_required_keys_is_rejected():
    with pytest.raises(WorkerFailed) as excinfo:
        launch_scrape_job(
            {"job": "probe"},
            timeout_s=60,
            command=[sys.executable, "-c", "print('{\"job\": \"probe\"}')"],
        )
    assert "status" in str(excinfo.value)


def test_a_worker_that_exceeds_its_timeout_is_killed_and_named():
    with pytest.raises(WorkerFailed) as excinfo:
        launch_scrape_job(
            {"job": "probe"},
            timeout_s=1,
            command=[sys.executable, "-c", "import time; time.sleep(30)"],
        )
    message = str(excinfo.value)
    assert "timeout" in message.lower() and "1" in message


def test_a_nonzero_exit_carries_the_stderr_tail():
    with pytest.raises(WorkerFailed) as excinfo:
        launch_scrape_job(
            {"job": "probe"},
            timeout_s=60,
            command=[
                sys.executable,
                "-c",
                "import sys; sys.stderr.write('BOOM the worker died\\n');"
                " sys.exit(7)",
            ],
        )
    assert "BOOM the worker died" in str(excinfo.value)
    assert "7" in str(excinfo.value)


def test_the_proxy_credential_is_scrubbed_out_of_a_failure_message():
    """
    A worker traceback can echo its own job spec, and the spec holds the
    residential proxy subscription credential. The launcher raises an exception
    somebody will log.
    """
    with pytest.raises(WorkerFailed) as excinfo:
        launch_scrape_job(
            {"job": "probe", "proxy_url": "http://user:hunter2@proxy.example:8000"},
            timeout_s=60,
            command=[
                sys.executable,
                "-c",
                "import sys; sys.stderr.write("
                "'failed on http://user:hunter2@proxy.example:8000');"
                " sys.exit(1)",
            ],
        )
    assert "hunter2" not in str(excinfo.value)
    assert "proxy.example" in str(excinfo.value), (
        "scrubbing removed the whole host too, which leaves nothing to debug "
        "with -- the credential is the secret, not the address"
    )


# ---------------------------------------------------------------------------
# 3b. The scrub covers BOTH encodings of the credential
#
# `worker_scraper/proxy.py::split_proxy_credential` percent-DECODES the userinfo
# and hands the decoded form to Playwright and to CDP `continue_with_auth`. So
# the string a driver traceback actually prints is the decoded one, while
# `_scrub` was splitting the spec's still-encoded URL. A leak in the other
# encoding is still a leak -- the CR-03 argv lesson, arriving in the log path.
#
# The path this text travels is not hypothetical:
#   worker stderr -> WorkerFailed -> _dead_letter(reason=...) -> log_event
#                                                             -> notifier.page
#                                                             -> log.warning
# ---------------------------------------------------------------------------

#: This project's own test credential, from `worker_scraper/proxy.py`'s suite.
ENCODED_PASSWORD = "s3cr3t%2Dpw"
DECODED_PASSWORD = "s3cr3t-pw"
ENCODED_PROXY = f"http://user:{ENCODED_PASSWORD}@proxy.example:8000"


def test_the_decoded_proxy_credential_is_scrubbed_too():
    """
    Mutation-verified: dropping `unquote(fragment)` from `_scrub`'s fragment set
    turns this red, and the assertion that turns red is the DECODED one -- the
    encoded assertion passes either way, which is exactly why the gap survived.
    """
    from research.worker_launch import _scrub

    spec = {"job": "probe", "proxy_url": ENCODED_PROXY}
    traceback_text = (
        "BrowserUnavailable: nodriver failed to fetch a page "
        f"(ProxyError: 407 for ProxyEndpoint(server='http://proxy.example:8000', "
        f"username='user', password='{DECODED_PASSWORD}'))"
    )

    scrubbed = _scrub(traceback_text, spec)

    assert DECODED_PASSWORD not in scrubbed, (
        "split_proxy_credential hands the DECODED password to the drivers, so "
        "the decoded form is the one a driver traceback prints"
    )
    assert ENCODED_PASSWORD not in scrubbed
    assert "proxy.example" in scrubbed, "the host is the debugging information"


def test_the_whole_url_is_scrubbed_in_either_encoding():
    from research.worker_launch import _scrub

    spec = {"job": "probe", "proxy_url": ENCODED_PROXY}
    decoded_url = f"http://user:{DECODED_PASSWORD}@proxy.example:8000"

    for echoed in (ENCODED_PROXY, decoded_url):
        scrubbed = _scrub(f"failed on {echoed}", spec)
        assert DECODED_PASSWORD not in scrubbed, echoed
        assert ENCODED_PASSWORD not in scrubbed, echoed
        assert "proxy.example:8000" in scrubbed, echoed


def test_a_short_credential_is_redacted_rather_than_printed():
    """
    The old floor (`len(fragment) >= 4`) was a floor on REDACTING AT ALL, so a
    three-character credential came out in the clear -- the wrong direction for
    a function whose whole job is not leaking one.

    It is kept only as the boundary between a blind `str.replace` and a
    token-anchored one, because a blind replace of a one-character username
    would shred the traceback this scrub exists to preserve. Both halves are
    asserted: the credential goes, the prose stays.

    Mutation-verified: restoring the `if len(fragment) >= 4:` guard turns the
    first assertion red; deleting the anchoring and always calling
    `str.replace` turns the last one red.
    """
    from research.worker_launch import _scrub

    spec = {"job": "probe", "proxy_url": "http://u:abc@proxy.example:8000"}
    text = "ProxyError: rejected credentials u / abc for the upstream pool"

    scrubbed = _scrub(text, spec)

    assert "abc" not in scrubbed
    assert " u " not in scrubbed
    assert "upstream pool" in scrubbed, (
        "a blind replace of the one-character username 'u' would have eaten "
        "every 'u' in the message, including this one"
    )


def test_a_longer_credential_containing_a_shorter_one_is_fully_redacted():
    """
    Fragments are redacted LONGEST-FIRST, and both fragments here are long
    enough for the blind `str.replace` branch -- which is where the ordering is
    load-bearing. Shortest-first would replace the username `s3cr` inside the
    password, leaving `<redacted>3t-pw`: most of the secret, in the clear, and
    now unmatchable because the string it was part of no longer exists.

    Mutation-found: the first version of this test used a two-character
    username, and reversing the sort left it GREEN -- the short fragment takes
    the token-anchored branch, which cannot match inside a longer word, so the
    ordering was not what the test was probing. A mutation that survives is a
    statement about the test, not about the code.
    """
    from research.worker_launch import _scrub

    spec = {"job": "probe", "proxy_url": "http://s3cr:s3cr3t-pw@proxy.example:8000"}
    scrubbed = _scrub("password=s3cr3t-pw user=s3cr", spec)
    assert "s3cr" not in scrubbed, scrubbed
    assert "3t-pw" not in scrubbed, scrubbed


# ---------------------------------------------------------------------------
# 4. The worker holds no privilege. Structurally.
# ---------------------------------------------------------------------------

FORBIDDEN_WORKER_IMPORTS = {
    "psycopg",
    "psycopg2",
    "supabase",
    "claude_agent_sdk",
    "anthropic",
}

FORBIDDEN_WORKER_MODULES = {
    "ops.secrets",
    "ops.store_secret",
    "db",
    "agents",
    "orchestrator",
    "publish",
    "generation",
    "notify",
    "metrics",
    "connectors",
}


def _all_imports(path: pathlib.Path) -> set[str]:
    """Every import in the file, at ANY nesting depth -- a lazy import inside a
    function grants exactly the same privilege as a top-level one."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def test_the_worker_package_imports_no_privileged_module():
    """
    The structural form of the plan's third prohibition. The worker fetches and
    returns; persistence, model calls and publishing are orchestrator-side. A
    worker that can reach the database has a process boundary that costs a
    subprocess spawn and buys nothing.
    """
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / "worker_scraper").rglob("*.py")):
        for imported in _all_imports(path):
            root = imported.split(".")[0]
            if root in FORBIDDEN_WORKER_IMPORTS or any(
                imported == banned or imported.startswith(banned + ".")
                for banned in FORBIDDEN_WORKER_MODULES
            ):
                offenders.append(f"{path.name}: {imported}")
    assert not offenders, f"the scraper worker imports privileged modules: {offenders}"


def test_the_privileged_import_scan_would_actually_catch_one(tmp_path):
    offender = tmp_path / "leaky.py"
    offender.write_text(
        "def go():\n    from ops.secrets import get_secret\n    return get_secret\n",
        encoding="utf-8",
    )
    assert "ops.secrets" in _all_imports(offender)


def test_the_worker_is_spawned_by_absolute_interpreter_path():
    """
    CLAUDE.md: LocalSystem does not inherit the operator's user PATH. A bare
    `python` resolves to nothing under the service account, and the failure
    arrives at 3am.
    """
    from research.worker_launch import worker_command

    command = worker_command()
    assert pathlib.Path(command[0]).is_absolute()
    assert pathlib.Path(command[0]).exists()
    assert command[1:] == ["-m", "worker_scraper"]


def test_the_worker_writes_nothing_but_the_envelope_to_stdout():
    """
    All logging goes to stderr. One stray print in the worker turns every
    envelope into a parse error on the launcher side.
    """
    env = build_worker_env({})
    completed = _spawn_worker(env, json.dumps({"job": "probe"}))
    assert completed.returncode == 0, completed.stderr[-800:]
    parsed = json.loads(completed.stdout)
    assert parsed["status"] == "ok"
    assert completed.stdout.count("\n") <= 1, (
        "stdout carried more than the single envelope line"
    )


def test_an_unknown_job_type_is_an_error_envelope_not_a_crash():
    with pytest.raises(WorkerFailed) as excinfo:
        launch_scrape_job({"job": "definitely-not-a-job"}, timeout_s=180)
    assert "definitely-not-a-job" in str(excinfo.value)


def test_REQ_003_the_worker_ships_no_engagement_capability():
    """
    REQ-003 is an invariant, and this phase is the one that puts a browser in
    the tree. The worker reads public pages. No like, no follow, no comment --
    not disabled, not gated: absent.
    """
    banned = ("def like", "def follow", "def comment", "def dm", "def reply")
    for path in sorted((REPO_ROOT / "worker_scraper").rglob("*.py")):
        source = path.read_text(encoding="utf-8").lower()
        for token in banned:
            assert token not in source, (
                f"{path.name} defines {token!r} -- REQ-003 forbids automated "
                "outbound engagement outright"
            )
