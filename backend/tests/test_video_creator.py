import asyncio
import json
import math
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi import FastAPI

from app.gateway.creator_access import asset_owner
from app.gateway.routers import video_creator
from app.gateway.video.audio import RATE, analyze_pcm, timeline
from app.gateway.video.service import Service
from app.gateway.video.store import Conflict, Store


def create(store):
    store.setup()
    store.save_audio(
        "owner",
        "hash",
        "pulse.wav",
        analysis={},
        audio_document="audio",
        analysis_document="analysis",
    )
    return store.create("owner", "create", "Vector retrieval", "9:16", 75, "hash", "motion")


@pytest.mark.asyncio
async def test_video_api_runs_the_business_graph_through_final(tmp_path, monkeypatch):
    bgm = "a" * 64
    stages = ("script", "storyboard", "remotion", "preview", "final")
    completed = asyncio.Queue()
    authored = []
    html = '<html><head></head><body><main data-composition-id="video" data-width="1920" data-height="1080" data-duration="75"></main></body></html>'
    saved_html = None

    async def model(task, schema, prompt, payload):
        authored.append(task["stage"])
        if task["stage"] == "script":
            return schema(title="Vector retrieval", paragraphs=["Intro", "Example", "Conclusion"])
        if task["stage"] == "storyboard":
            assert payload["script"]["title"] == "Vector retrieval"
            return schema(style="Typography", html=html, shots=[dict(start=start, end=start + 25, screen_text=f"Scene {start}", visual="Title", transition="Cut", accent=None) for start in (0, 25, 50)])
        assert payload["shot_count"] == 3
        return schema(summary="Animated cards", source="import {shots} from './shots'; export default function Video(){return shots[0].screen_text;}")

    async def motion(task, tool, args):
        nonlocal saved_html
        assert task["installation"] == "motion"
        if tool == "openmotion_create_project":
            return {"projectId": "native"}
        if tool == "openmotion_edit_project":
            saved_html = args["files"][0]["content"]
            return {"revision": 2, "version": {"versionId": "board"}}
        if "file" in args:
            return {"currentVersionId": "board", "file": {"content": saved_html}, "hyperframesCli": "fixture-hyperframes"}
        return {"revision": 1, "currentVersionId": None}

    async def command(program, *args, **kwargs):
        if "snapshot" in args:
            directory = Path(args[args.index("--output") + 1])
            directory.mkdir()
            frames = []
            for index, time in enumerate(args[args.index("--at") + 1].split(",")):
                frame = directory / f"{index}.png"
                frame.write_bytes(b"frame")
                frames.append({"time": float(time), "path": str(frame)})
            return json.dumps({"frames": frames}).encode()
        if "-show_format" in args:
            width, height = (1280, 720) if rendered[-1] == "preview" else (1920, 1080)
            return json.dumps(
                {
                    "streams": [
                        {"codec_type": "video", "codec_name": "h264", "width": width, "height": height, "avg_frame_rate": "30/1"},
                        {"codec_type": "audio", "codec_name": "aac"},
                    ],
                    "format": {"duration": 75},
                }
            ).encode()
        _, mode, _, output, _ = args
        rendered.append(mode)
        output = Path(output)
        if mode == "interactive":
            (output / "poster.png").write_bytes(b"poster")
            (output / "player").mkdir()
            (output / "player/index.html").write_text("<p>Preview</p>", encoding="utf-8")
        else:
            (output / "video.mp4").write_bytes(mode.encode())
        return b""

    async def prepare_audio(source, output, timing, seconds):
        output.write_bytes(source.read_bytes())

    rendered = []
    monkeypatch.setattr(video_creator, "get_current_user_from_request", lambda _: asyncio.sleep(0))
    monkeypatch.setattr(video_creator, "get_app_config", lambda: None)
    monkeypatch.setattr(video_creator, "authorize_model_use", lambda *args, **kwargs: None)
    monkeypatch.setattr(video_creator.openmotion, "available_installation", lambda: asyncio.sleep(0, result="motion"))
    monkeypatch.setattr("app.gateway.video.service.command", command)
    monkeypatch.setattr("app.gateway.video.service.prepare_audio", prepare_audio)
    service = Service(tmp_path, model=model, motion=motion, workspace=lambda _: asyncio.sleep(0, result="studio"), archive=None, download=lambda *_: asyncio.sleep(0, result=b"audio"))
    app = FastAPI()
    app.include_router(video_creator.router)
    app.dependency_overrides[asset_owner] = lambda: "owner"
    app.state.video_creator = service
    loop = asyncio.get_running_loop()
    finish = service.store.finish

    def record_completion(task, output=None, error=None):
        finish(task, output, error)
        loop.call_soon_threadsafe(completed.put_nowait, task["id"])

    monkeypatch.setattr(service.store, "finish", record_completion)
    await service.start()
    try:
        service.store.save_audio("owner", bgm, "pulse.wav", analysis={"duration": 75, "beats": [], "accents": [], "confidence": 0}, audio_document="audio", analysis_document="analysis")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/video-creator/") as client:
            response = await client.post("projects", json={"request": "create-video-request", "theme": "Vector retrieval", "ratio": "16:9", "seconds": 75, "bgm": bgm})
            assert response.status_code == 200, response.text
            project = "projects/" + response.json()["id"]
            for index, stage in enumerate(stages):
                version = await asyncio.wait_for(completed.get(), timeout=10)
                state = (await client.get(project)).json()
                task = state["tasks"][-1]
                assert state["current"] == task["id"] == version
                assert (task["stage"], task["status"], task["error"]) == (stage, "complete" if stage == "final" else "review", None)
                if stage != "final":
                    response = await client.post(project + "/decisions", json={"request": f"approve-stage-{index:02}", "version": version, "action": "approve"})
                    assert response.status_code == 200, response.text
            response = await client.get(f"{project}/versions/{version}/output/video.mp4")
            assert response.content == b"final"
    finally:
        await service.stop()

    assert authored == ["script", "storyboard", "remotion"]
    assert rendered == ["interactive", "preview", "final"]


@pytest.mark.asyncio
async def test_export_uses_local_node_for_legacy_approved_source(tmp_path, monkeypatch):
    service = Service(tmp_path, model=None, motion=None, workspace=None, archive=None, download=None)
    approved = {"id": "approved", "project": "project"}
    source = service.directory(approved) / "input"
    source.mkdir(parents=True)
    (source / "spec.json").write_text("{}")
    approved["output"] = {"files": service.hash_inputs(source), "renderer": "sha256:old-image"}
    monkeypatch.setattr(service.store, "get_task", lambda _: approved)
    monkeypatch.setenv("HAPPAIN_VIDEO_NODE", "test-node")
    monkeypatch.setenv("HAPPAIN_VIDEO_FFPROBE", "test-ffprobe")

    async def command(program, *args, **kwargs):
        if program == "test-node":
            runner, mode, input_dir, output_dir, _ = args
            assert runner.endswith("render.mjs")
            assert mode == "preview"
            assert input_dir == str(source)
            (Path(output_dir) / "video.mp4").write_bytes(b"video")
            return b""
        assert program == "test-ffprobe"
        return b'{"streams":[{"codec_type":"video","codec_name":"h264","width":1280,"height":720,"avg_frame_rate":"30/1"},{"codec_type":"audio","codec_name":"aac"}],"format":{"duration":"75"}}'

    monkeypatch.setattr("app.gateway.video.service.command", command)
    task = {"id": "export", "project": "project", "stage": "preview", "ratio": "16:9", "seconds": 75, "inputs": {"remotion": "approved"}}
    result = await service.export({"task": task})
    assert result["output"]["source_version"] == "approved"
    assert result["output"]["video"] == "output/video.mp4"


def test_decisions_rewind_and_reuse_components(tmp_path):
    store = Store(tmp_path)
    project = create(store)
    script = store.claim()
    store.finish(script, {"title": "Vector retrieval"})
    storyboard = store.decide("owner", project, "approve-script", script["id"], "approve")
    assert store.decide("owner", project, "approve-script", script["id"], "approve") == storyboard
    with pytest.raises(Conflict, match="outdated"):
        store.decide("owner", project, "stale", script["id"], "approve")
    board = store.claim()
    store.save_integration(
        board["id"],
        {"workspace": "studio", "projectId": "native", "versionId": "first"},
    )
    store.recover()
    assert store.claim()["id"] == board["id"]
    store.finish(board, {"shots": []})
    store.decide("owner", project, "approve-board", board["id"], "approve")
    remotion = store.claim()
    store.finish(
        remotion,
        {
            "components": [{"name": "Title", "source": "tsx", "props": {}, "tags": ["typography"]}],
            "dependencies": {},
            "poster": "poster.png",
        },
    )
    store.decide("owner", project, "approve-remotion", remotion["id"], "approve")
    assert store.components("owner", "9:16")[0]["source"] == "tsx"
    assert store.claim(("script", "storyboard", "remotion")) is None
    preview = store.claim(("preview", "final"))
    store.finish(preview, {"video": "video.mp4"})
    final_id = store.decide("owner", project, "approve-preview", preview["id"], "approve")
    final = store.claim(("preview", "final"))
    assert final["id"] == final_id
    assert final["inputs"]["remotion"] == remotion["id"]
    assert final["inputs"]["preview"] == preview["id"]
    store.finish(final, {"video": "1080p.mp4"})
    assert [task["id"] for task in store.unarchived_finals("owner")] == [final_id]
    assert store.unarchived_finals("different-owner") == []
    store.mark_archived(final_id)
    assert store.unarchived_finals("owner") == []
    assert store.get_task(final_id)["output"]["video"] == "1080p.mp4"
    store.decide(
        "owner",
        project,
        "revise",
        final_id,
        "revise",
        "storyboard",
        "Improve the title",
    )
    new_board = store.claim()
    assert new_board["stage"] == "storyboard"
    assert new_board["inputs"] == {"script": script["id"]}
    assert store.motion_project(project) == {
        "workspace": "studio",
        "projectId": "native",
    }
    with pytest.raises(KeyError):
        store.view("different-owner", project)


def test_audio_timing():
    samples = np.zeros(8 * RATE, dtype="<f4")
    for index in range(1, 16):
        start = index * RATE // 2
        samples[start : start + 700] = np.sin(np.arange(700) * 0.1) * (0.8 if index % 4 == 0 else 0.3)
    analysis = analyze_pcm(samples.tobytes())
    assert math.isclose(analysis["bpm"], 120, abs_tol=4)
    assert analysis["beats"] and analysis["accents"]
    assert any(1.9 <= time <= 2.1 for time in analysis["accents"])
    adjusted = timeline(analysis, 75)
    assert max(adjusted["beats"]) < 75 and adjusted["repeats"] > 1


def test_storyboard_layout_can_be_imported_against_new_project_shots():
    source = "import {shots} from './shots';\nexport default function Video(){return shots.length;}"
    (first,) = Service.layout_component(source, "Type layout")
    (second,) = Service.layout_component(source, "Another summary")
    assert first["name"] == second["name"]
    assert "from '../shots'" in first["source"]
    assert first["props"]["durationInFrames"] == "number"
    assert Service.layout_component(source + "\nimport Chart from './Chart';", "Chart") == []


def test_upload_reuses_analysis_and_retries_archive(tmp_path, monkeypatch):
    async def run():
        analyses = []
        archives = []

        async def analyze(path):
            analyses.append(path)
            return {"bpm": 120}

        async def archive(owner, name, data, metadata):
            archives.append(name)
            if len(archives) == 2:
                raise RuntimeError("archive unavailable")
            return str(len(archives))

        monkeypatch.setattr("app.gateway.video.service.analyze", analyze)
        service = Service(
            tmp_path,
            model=None,
            motion=None,
            workspace=None,
            archive=archive,
            download=None,
        )
        service.store.setup()
        data = b"same bytes"
        first, second = await asyncio.gather(
            service.upload("owner", "original.wav", data),
            service.upload("owner", "renamed.wav", data),
            return_exceptions=True,
        )
        assert isinstance(first, RuntimeError)
        assert isinstance(second, str)
        assert await service.upload("owner", "another-name.wav", data) == second
        assert len(analyses) == 1 and len(archives) == 3
        assert json.loads(service.store.audio("owner", second)["analysis"])["bpm"] == 120

    asyncio.run(run())


@pytest.mark.asyncio
async def test_reupload_replaces_legacy_archives_and_resumes_after_partial_failure(tmp_path):
    from app.gateway.video.audio import digest

    data = b"same bytes"
    key = digest(data)
    kinds = []

    async def archive(owner, name, contents, metadata):
        kinds.append(metadata["asset_kind"])
        if len(kinds) == 2:
            raise RuntimeError("archive unavailable")
        return f"r2-{len(kinds)}"

    service = Service(tmp_path, model=None, motion=None, workspace=None, archive=archive, download=None, archive_is_current=lambda value: bool(value and value.startswith("r2-")))
    service.store.setup()
    service.store.save_audio("owner", key, "pulse.wav", analysis={"bpm": 120}, audio_document="old-audio", analysis_document="old-analysis")
    with pytest.raises(RuntimeError, match="archive unavailable"):
        await service.upload("owner", "pulse.wav", data)
    assert service.store.audio("owner", key)["audio_document"] == "r2-1"
    assert service.store.audio("owner") == []
    assert await service.upload("owner", "pulse.wav", data) == key
    assert service.store.audio("owner", key)["analysis_document"] == "r2-3"
    assert kinds == ["video_bgm", "video_bgm_analysis", "video_bgm_analysis"]
