"""Run the actual Linux Chromium suites with separate API data and workers.

Run with the project's venv after `npm --prefix frontend run build`. This suite
uses Linux executable paths; platform packaging is verified separately in CI.
No user data, paid credentials, or remote publication are required. Optional
local image runtime/model fixture paths are inherited from the environment.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
# This test writes a completed scene fixture directly, so it also owns its DB.
ISOLATED_FIXTURES = {"story-variant-cancel-v7.spec.ts"}
# These scenarios assert an empty initial history, or require two stores.
DEDICATED_FIXTURES = {"course-card-v7.spec.ts", "course-costs-v7.spec.ts", "course-revision-v7.spec.ts", "factual-spoken-v7.spec.ts", "story-reference-archives-v7.spec.ts", "story-job-archives-v7.spec.ts", "story-world-extraction-v7.spec.ts", "story-world-chunks-v7.spec.ts", "subtitle-delivery-v7.spec.ts", "factual-story-archives-v7.spec.ts", "imported-subtitle-fonts.spec.ts"}
DEDICATED_FIXTURES.update({"native-cutout-layers-v7.spec.ts", "film-observations-v7.spec.ts"})
DEDICATED_FIXTURES.update({"native-mask-transitions-v7.spec.ts", "story-font-archives-v7.spec.ts"})
DEDICATED_FIXTURES.add("selected-subject-v7.spec.ts")
# Deletion permanently retires stable channel IDs; it cannot restore shared fixtures.
DEDICATED_FIXTURES.add("channel-delete.spec.ts")
DATA_KEYS = ("STORY_EDITOR", "LANGUAGE", "CAMERA", "PIPELINE", "VARIANT_TEST",
             "VISUAL_REVIEW", "CREATIVE", "WORLD", "WORLD_EXTRACTION", "BRAND_VIDEO", "COURSE_VIDEO", "COURSE_COSTS", "COURSE_REVISION", "SPOKEN_BROWSER", "TRANSFER_SOURCE", "SUBTITLE_DELIVERY")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="New evidence directory; its private data subdirectories must not exist")
    parser.add_argument("--group", choices=("all", "general", "isolated"), default="all")
    parser.add_argument("--spec", action="append", default=[],
                        help="Run only this spec filename; repeat for an integration subset")
    parser.add_argument("--max-parallel", type=int, default=3,
                        help="Maximum simultaneous browser groups; each runs real media workers")
    args = parser.parse_args()
    if args.max_parallel < 1:
        raise ValueError("--max-parallel must be positive")
    output = args.output.resolve()
    if sys.platform != "linux":
        raise SystemExit("These existing browser fixtures use Linux venv paths; use Linux for this suite.")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise SystemExit("Build the current frontend before running browser verification.")
    output.mkdir(parents=True, exist_ok=True)
    files = sorted((ROOT / "frontend/tests").glob("*.spec.ts"))
    if args.spec:
        missing = set(args.spec) - {path.name for path in files}
        if missing:
            raise ValueError(f"Unknown browser spec files: {sorted(missing)}")
        files = [path for path in files if path.name in args.spec]
    groups = {"general": [], "isolated": []}
    for path in files:
        group = path.name.removesuffix('.spec.ts') if path.name in DEDICATED_FIXTURES else (
            "isolated" if "--once" in path.read_text(encoding="utf-8") or path.name in ISOLATED_FIXTURES else "general")
        groups.setdefault(group, []).append(path)
        if path.name == "factual-story-archives-v7.spec.ts":
            groups["factual-story-reexport-v7"] = [path]
    selected = {name: paths for name, paths in groups.items() if paths and (
        args.group == "all" or (name == "general") == (args.group == "general"))}
    if not selected:
        raise ValueError("No specs match the selected group")
    processes, logs, runners = [], [], {}
    summary = {"code_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
               "tracked_changes": subprocess.check_output(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, text=True).splitlines(),
               "max_parallel": args.max_parallel,
               "groups": {}, "scope": "Actual local browser/API/worker, no live provider-quality claim"}

    def launch(command, log_path, env, cwd=ROOT):
        log = log_path.open("w", encoding="utf-8"); logs.append(log)
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        processes.append(process)
        return process

    def start_api(data, directory, env, *, synthetic_world=False):
        port = free_port(); url = f"http://127.0.0.1:{port}"
        command = ([sys.executable, "tests/support/world_extraction_server.py"] if synthetic_world
                   else [sys.executable, "-m", "studio.api"])
        api = launch(command + ["--data-dir", str(data), "--port", str(port)], directory / "api.log", env)
        deadline = time.monotonic() + 45
        while True:
            if api.poll() is not None:
                raise RuntimeError(f"API exited; see {directory / 'api.log'}")
            try:
                with urllib.request.urlopen(url + "/api/health", timeout=2) as response:
                    if json.load(response).get("ok"):
                        return url
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"API readiness timed out; see {directory / 'api.log'}")
            time.sleep(.1)

    try:
        for group, paths in selected.items():
            while sum(process.poll() is None for process, _ in runners.values()) >= args.max_parallel:
                time.sleep(.25)
            directory = output / group; directory.mkdir(exist_ok=True)
            factual_fixture = group in {"factual-story-archives-v7", "factual-story-reexport-v7"}
            font_transfer_fixture = group == "story-font-archives-v7"
            imported_font_fixture = group == "imported-subtitle-fonts"
            cutout_fixture = group == "native-cutout-layers-v7"
            film_fixture = group == "film-observations-v7"
            mask_fixture = group == "native-mask-transitions-v7"
            subject_fixture = group == "selected-subject-v7"
            data = directory / ("fixture/source" if factual_fixture or font_transfer_fixture else
                                "imported-font-browser-data" if imported_font_fixture else
                                "native-cutout-browser-data" if cutout_fixture else
                                "film-observations-browser-data" if film_fixture else
                                "native-mask-browser-data" if mask_fixture else
                                "selected-subject-browser-data" if subject_fixture else "data")
            if data.exists():
                raise ValueError(f"Refusing to reuse previous jobs or user data: {data}")
            env = os.environ.copy()
            if any(path.name == "subtitle-import-v7.spec.ts" for path in paths):
                subtitle_fixture = directory / "subtitle-import-fixture"
                fixture_log = directory / "subtitle-import-fixture.log"
                try:
                    with fixture_log.open("w", encoding="utf-8") as log:
                        subprocess.run([sys.executable, "scripts/verify_subtitle_import.py",
                                        "--output", str(subtitle_fixture),
                                        "--metadata-dir", str(subtitle_fixture)],
                                       cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                       check=True, timeout=60)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                    summary["groups"][group] = {"files": [p.name for p in paths],
                        "phase": "fixture", "error": type(error).__name__,
                        "fixture_log": str(fixture_log),
                        "not_started": True, "passed": 0, "exit_code": 1}
                    print(json.dumps({group: summary["groups"][group]}, ensure_ascii=False), flush=True)
                    continue
                env["FELINEMA_SUBTITLE_IMPORT_FIXTURE"] = str(subtitle_fixture)
            if factual_fixture or font_transfer_fixture:
                fixture = directory / "fixture"
                builder = "font_story_archive_fixture.py" if font_transfer_fixture else "factual_story_archive_fixture.py"
                command = [sys.executable, "tests/support/"+builder, "--directory", str(fixture)]
                if group == "factual-story-reexport-v7": command.append("--reexport")
                try:
                    with (directory / "fixture.log").open("w", encoding="utf-8") as log:
                        subprocess.run(command, cwd=ROOT, env=env,
                                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                    summary["groups"][group] = {"files": [p.name for p in paths],
                        "phase": "fixture", "error": type(error).__name__,
                        "fixture_log": str(directory / "fixture.log"),
                        "not_started": True, "passed": 0, "exit_code": 1}
                    print(json.dumps({group: summary["groups"][group]}, ensure_ascii=False), flush=True)
                    continue
                info = json.loads((fixture / "source-info.json").read_text(encoding="utf-8"))
                data = Path(info["source_data"]).resolve()
                data.relative_to(fixture.resolve())
                env["FELINEMA_FONT_BROWSER_FIXTURE" if font_transfer_fixture else "FELINEMA_FACTUAL_BROWSER_FIXTURE"] = str(fixture)
            else:
                data.mkdir()
            for key in DATA_KEYS:
                env[f"FELINEMA_{key}_DATA"] = str(data)
            if imported_font_fixture or cutout_fixture or film_fixture or mask_fixture or subject_fixture:
                env["FELINEMA_TEST_DATA"] = str(data)
                env["FELINEMA_TEST_EVIDENCE"] = str(directory / "evidence")
            report = directory / "tests.xml"
            env["PLAYWRIGHT_JUNIT_OUTPUT_FILE"] = str(report)
            synthetic_world = group in {"story-world-extraction-v7", "story-world-chunks-v7"}
            url = start_api(data, directory, env, synthetic_world=synthetic_world)
            env["FELINEMA_TEST_URL"] = url
            if group in {"story-reference-archives-v7", "story-job-archives-v7", "factual-story-archives-v7", "factual-story-reexport-v7", "story-font-archives-v7"}:
                target = directory / "target"; target.mkdir()
                target_data = target / "data"; target_data.mkdir()
                env["FELINEMA_ARCHIVE_TARGET_URL"] = start_api(target_data, target, env)
                env["FELINEMA_ARCHIVE_TARGET_DATA"] = str(target_data)
                env["FELINEMA_TRANSFER_TARGET_URL"] = env["FELINEMA_ARCHIVE_TARGET_URL"]
                env["FELINEMA_TRANSFER_TARGET_DATA"] = str(target_data)
            if group == "general":
                launch([sys.executable, "-m", "studio.worker", "--data-dir", str(data)], directory / "worker.log", env)
            test = launch(["node", "node_modules/@playwright/test/cli.js", "test", *["tests/" + p.name for p in paths],
                           "--reporter=list,junit", "--output=" + str(directory / "playwright")], directory / "browser.log", env, ROOT / "frontend")
            runners[group] = (test, report)
            summary["groups"][group] = {"files": [p.name for p in paths], "data_dir": str(data), "url": url,
                                       "permanent_worker": group == "general", "report": str(report),
                                       "api_model_fixture": "Explicit synthetic world responses; real API/worker/media" if synthetic_world else
                                           "Synthetic editorial replies in fresh native-dispatch seed; real API/worker/media" if factual_fixture else None}
            print(f"Started {group}: {len(paths)} files, {url}, data {data}", flush=True)
        while any(process.poll() is None for process, _ in runners.values()):
            time.sleep(.5)
        success = not any(row.get("error") for row in summary["groups"].values())
        for group, (process, report) in runners.items():
            row = summary["groups"][group]; row["exit_code"] = process.returncode
            if report.exists():
                xml = ET.parse(report).getroot()
                row["result"] = {key: int(xml.get(key, "0")) for key in ("tests", "failures", "errors", "skipped")}
                row["passed"] = row["result"]["tests"] - sum(row["result"][key] for key in ("failures", "errors", "skipped"))
                success &= process.returncode == 0 and row["result"]["tests"] > 0 and not any(row["result"][key] for key in ("failures", "errors", "skipped"))
            else:
                row["error"] = "JUnit report missing"; success = False
            print(json.dumps({group: row}, ensure_ascii=False), flush=True)
        summary["passed"] = success
        return 0 if success else 1
    finally:
        for process in reversed(processes): stop(process)
        for log in logs: log.close()
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
