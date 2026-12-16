import asyncio
import json
import math

import numpy as np
import pytest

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
