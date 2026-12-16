import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
from html.parser import HTMLParser
from itertools import pairwise
from pathlib import Path
from typing import Literal, TypedDict

from filelock import FileLock
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from .audio import analyze, binary, command, digest, prepare_audio, timeline
from .store import STAGES, Store

logger = logging.getLogger(__name__)
DEPENDENCIES = {"react": "19.2.0", "remotion": "4.0.550"}
STORYBOARD_POLICY = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'\">"


class StoryboardHTML(HTMLParser):
    root = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if "data-composition-id" in fields:
            if self.root is not None:
                raise ValueError("Expected one storyboard composition")
            self.root = (self.get_starttag_text(), fields)
        if tag in {
            "script",
            "iframe",
            "object",
            "embed",
            "link",
            "base",
            "form",
        }:
            raise ValueError("Unsupported storyboard element")
        if tag == "meta" and not ((len(fields) == 1 and (fields.get("charset") or "").lower() == "utf-8") or (fields.keys() == {"name", "content"} and fields["name"] == "viewport")):
            raise ValueError("Unsupported storyboard metadata")
        for name, value in attrs:
            if name.startswith("on") or name in {
                "src",
                "srcset",
                "srcdoc",
                "poster",
                "action",
                "ping",
            }:
                raise ValueError("Unsupported storyboard attribute")
            if name in {"href", "xlink:href"} and not (value or "").startswith("#"):
                raise ValueError("Storyboard links must refer to an internal element")
            if name == "style":
                self.handle_data(value or "")

    def handle_data(self, data):
        if re.search(r"@import|\burl\s*\(", data, re.IGNORECASE):
            raise ValueError("Unsupported storyboard stylesheet resource")


def locked_html(html, ratio, seconds):
    parser = StoryboardHTML()
    parser.feed(html)
    parser.close()
    opening = re.search(r"<head\s*>", html, re.IGNORECASE)
    if not opening or not parser.root:
        raise ValueError("Storyboard requires a head element and a root composition")
    root_tag, fields = parser.root
    width, height = (1080, 1920) if ratio == "9:16" else (1920, 1080)
    if (fields.get("data-width"), fields.get("data-height")) != (
        str(width),
        str(height),
    ):
        raise ValueError("Storyboard dimensions do not match the selected aspect ratio")
    if float(fields.get("data-duration") or 0) != seconds:
        raise ValueError("Storyboard composition has the wrong duration")
    if "data-no-timeline" not in fields:
        html = html.replace(root_tag, root_tag[:-1] + " data-no-timeline>", 1)
    return html[: opening.end()] + STORYBOARD_POLICY + html[opening.end() :]


def write_atomically(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(value, "utf-8")
    temporary.replace(path)


class WorkspaceChanged(Exception):
    detail = "openmotion_workspace_changed"


class RemotionBuildError(RuntimeError):
    """Build diagnostics that the authoring model can use to repair its code."""


class Script(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    paragraphs: list[str] = Field(min_length=3, max_length=24)


class Shot(BaseModel):
    start: float
    end: float
    screen_text: str
    visual: str
    transition: str
    accent: float | None


class Storyboard(BaseModel):
    style: str
    shots: list[Shot] = Field(min_length=3, max_length=24)
    html: str = Field(min_length=40, max_length=40000)


class Component(BaseModel):
    name: str = Field(pattern=r"^[A-Z][A-Za-z0-9]{0,63}$")
    source: str = Field(min_length=10, max_length=26000)
    props: dict[str, str]
    tags: list[str] = Field(max_length=12)


class Remotion(BaseModel):
    summary: str
    source: str = Field(min_length=10, max_length=45000)
    components: list[Component] = Field(default_factory=list, max_length=8)
    reuse: list[str] = Field(default_factory=list, max_length=6)


class GraphState(TypedDict, total=False):
    task: dict
    output: dict


class Service:
    def __init__(self, root, *, model, motion, workspace, archive, download, authorize=None):
        self.store = Store(root)
        self.root = root
        self.model = model
        self.motion = motion
        self.workspace = workspace
        self.archive = archive
        self.download = download
        self.authorize = authorize
        self.wake = asyncio.Event()
        self.render_wake = asyncio.Event()
        self.workers = []
        self.lock = None
        self.audio_locks = {}
        graph = StateGraph(GraphState)
        nodes = {
            "script": self.script,
            "storyboard": self.storyboard,
            "remotion": self.remotion,
            "preview": self.export,
            "final": self.export,
        }
        for key, node in nodes.items():
            graph.add_node(key, node)
            graph.add_edge(key, END)
        graph.add_conditional_edges(
            START,
            lambda state: state["task"]["stage"],
            dict(zip(STAGES, STAGES, strict=True)),
        )
        self.graph = graph.compile()

    async def start(self):
        await asyncio.to_thread(self.store.setup)
        self.lock = FileLock(self.root / "worker.lock", thread_local=False)
        await asyncio.to_thread(self.lock.acquire, timeout=0)
        await asyncio.to_thread(self.store.recover)
        self.workers = [
            asyncio.create_task(self.work(STAGES[:3], self.wake), name="knowledge-video-worker"),
            asyncio.create_task(self.work(STAGES[3:], self.render_wake), name="knowledge-video-render"),
        ]

    async def stop(self):
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        if self.lock:
            await asyncio.to_thread(self.lock.release)

    def notify(self):
        self.wake.set()
        self.render_wake.set()

    async def work(self, stages, wake):
        while True:
            wake.clear()
            task = await asyncio.to_thread(self.store.claim, stages)
            if not task:
                await wake.wait()
                continue
            try:
                if self.authorize:
                    await self.authorize(task["owner"])
                state = await self.graph.ainvoke({"task": task})
                await asyncio.to_thread(self.store.finish, task, state["output"])
            except Exception as exc:
                logger.warning(
                    "Video stage %s (%s) failed",
                    task["stage"],
                    task["id"],
                    exc_info=True,
                )
                detail = getattr(exc, "detail", "")
                error = detail if isinstance(detail, str) and re.fullmatch(r"(?:openmotion|video|weknora)_[a-z_]+", detail) else f"video_{task['stage']}_failed"
                await asyncio.to_thread(self.store.finish, task, error=error)

    async def upload(self, owner, name, data):
        key = digest(data)
        lock, count = self.audio_locks.get(key, (asyncio.Lock(), 0))
        self.audio_locks[key] = lock, count + 1
        try:
            async with lock:
                record = await asyncio.to_thread(self.store.audio, owner, key)
                if not record or not record["analysis"]:
                    path = self.root / "incoming" / (key + Path(name).suffix.lower())
                    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
                    try:
                        await asyncio.to_thread(path.write_bytes, data)
                        analysis = await analyze(path)
                        await asyncio.to_thread(self.store.save_audio, owner, key, name, analysis=analysis)
                    finally:
                        await asyncio.to_thread(path.unlink, missing_ok=True)
                    record = await asyncio.to_thread(self.store.audio, owner, key)
                if not record["audio_document"]:
                    audio_id = await self.archive(owner, name, data, {"sha256": key, "asset_kind": "video_bgm"})
                    await asyncio.to_thread(self.store.save_audio, owner, key, name, audio_document=audio_id)
                    record["audio_document"] = audio_id
                if not record["analysis_document"]:
                    payload = json.dumps(
                        {
                            "audio_document": record["audio_document"],
                            "sha256": key,
                            **json.loads(record["analysis"]),
                        },
                        ensure_ascii=False,
                    ).encode()
                    analysis_id = await self.archive(
                        owner,
                        f"bgm-{key}.json",
                        payload,
                        {"sha256": key, "asset_kind": "video_bgm_analysis"},
                    )
                    await asyncio.to_thread(
                        self.store.save_audio,
                        owner,
                        key,
                        name,
                        analysis_document=analysis_id,
                    )
                return key
        finally:
            lock, count = self.audio_locks[key]
            if count == 1:
                del self.audio_locks[key]
            else:
                self.audio_locks[key] = lock, count - 1

    async def audio_tool(self, task):
        row = await asyncio.to_thread(self.store.audio, task["owner"], task["bgm"])
        return timeline(json.loads(row["analysis"]), task["seconds"])

    async def previous(self, task, stage):
        parent = await asyncio.to_thread(self.store.get_task, task["inputs"][stage])
        return parent["output"]

    async def revision(self, task):
        if not task["feedback"]:
            return None
        project = await asyncio.to_thread(self.store.view, task["owner"], task["project"])
        prior = next(
            (item for item in reversed(project["tasks"]) if item["id"] != task["id"] and item["stage"] == task["stage"] and item["output"]),
            None,
        )
        if prior:
            previous = {key: value for key, value in prior["output"].items() if key not in {"files", "player", "poster", "preview", "video", "renderer"}}
            if task["stage"] == "remotion":
                source = self.directory({**task, "id": prior["id"]}) / "input/src/Video.tsx"
                if await asyncio.to_thread(source.is_file):
                    previous["source"] = await asyncio.to_thread(source.read_text, "utf-8")
            return previous

    async def script(self, state):
        task = state["task"]
        result = await self.model(
            task,
            Script,
            "Write a Chinese animated knowledge video. Output text for reading on screen only, no voice. Use a hook, concrete explanations and a conclusion. Fit reading pace to the target seconds. Avoid invented facts.",
            {
                "topic": task["theme"],
                "seconds": task["seconds"],
                "previous": await self.revision(task),
                "feedback": task["feedback"],
            },
        )
        return {"output": result.model_dump()}

    def directory(self, task):
        return self.root / "projects" / task["project"] / task["id"]

    async def storyboard(self, state):
        task = state["task"]
        timing = await self.audio_tool(task)
        script = await self.previous(task, "script")
        linked = dict(task["integration"] or await asyncio.to_thread(self.store.motion_project, task["project"]))
        workspace = await self.workspace(task)
        if linked.get("workspace", workspace) != workspace:
            raise WorkspaceChanged()
        linked["workspace"] = workspace
        operation = linked.setdefault("operation", task["id"])
        await asyncio.to_thread(self.store.save_integration, task["id"], linked)
        task = {**task, "integration": linked}
        draft_file = self.directory({**task, "id": operation}) / "draft.json"
        await asyncio.to_thread(draft_file.parent.mkdir, parents=True, exist_ok=True)
        if await asyncio.to_thread(draft_file.is_file):
            result = Storyboard.model_validate_json(await asyncio.to_thread(draft_file.read_text, "utf-8"))
        else:
            result = await self.model(
                task,
                Storyboard,
                (
                    "Create an OpenMotion/Hyperframes storyboard. Return raw HTML in html, with <head> and a single composition root with data-composition-id, data-start=0, data-duration, data-width "
                    "and data-height. The canvas is 1080x1920 for 9:16 and 1920x1080 for 16:9. Use local CSS and optional inline SVG. Give each scene class=clip and data-start, data-duration and "
                    "data-track-index. Do not use external links, scripts, CSS url(), or metadata other than charset and viewport. Specify typography, visual actions, sound cues and transitions. The "
                    "shots are contiguous, begin at 0 and end at the exact requested seconds. Use the approved text. Accent times must come from the supplied list or be null."
                ),
                {
                    "script": script,
                    "ratio": task["ratio"],
                    "seconds": task["seconds"],
                    "accents": timing["accents"],
                    "confidence": timing["confidence"],
                    "previous": await self.revision(task),
                    "feedback": task["feedback"],
                },
            )
            shots = result.shots
            if (
                abs(shots[0].start) > 0.001
                or abs(shots[-1].end - task["seconds"]) > 0.001
                or any(shot.start < 0 or shot.end <= shot.start or (shot.accent is not None and (not shot.start <= shot.accent <= shot.end or all(abs(shot.accent - accent) > 0.02 for accent in timing["accents"]))) for shot in shots)
                or any(abs(first.end - second.start) > 0.001 for first, second in pairwise(shots))
            ):
                raise ValueError("Invalid storyboard timeline")
            result.html = locked_html(result.html, task["ratio"], task["seconds"])
            await asyncio.to_thread(write_atomically, draft_file, result.model_dump_json())
        if not linked.get("projectId"):
            created = await self.motion(
                task,
                "openmotion_create_project",
                {
                    "projectType": "natural_language",
                    "title": script["title"],
                    "namingLanguage": "zh-CN",
                    "requirements": result.style,
                    "requestId": f"video-create-{linked['operation']}",
                },
            )
            linked["projectId"] = created["projectId"]
            await asyncio.to_thread(self.store.save_integration, task["id"], linked)
        pid = linked["projectId"]
        if not linked.get("edit"):
            current = await self.motion(task, "openmotion_get_project", {"projectId": pid})
            linked["edit"] = {
                "projectId": pid,
                "expectedRevision": current["revision"],
                "expectedVersionId": current["currentVersionId"],
                "requestId": f"video-edit-{linked['operation']}",
                "presentation": "background",
                "files": [{"path": "index.html", "content": result.html}],
            }
            await asyncio.to_thread(self.store.save_integration, task["id"], linked)
        if not linked.get("versionId"):
            saved = await self.motion(task, "openmotion_edit_project", linked["edit"])
            linked.update(revision=saved["revision"], versionId=saved["version"]["versionId"])
            await asyncio.to_thread(self.store.save_integration, task["id"], linked)
        checked = await self.motion(
            task,
            "openmotion_get_project",
            {
                "projectId": pid,
                "expectedRevision": linked["revision"],
                "file": {"path": "index.html", "length": 200000},
            },
        )
        native = checked.get("file") or checked
        html = native.get("content")
        if html != result.html or checked["currentVersionId"] != linked["versionId"]:
            raise RuntimeError("OpenMotion snapshot differs from the authored source")
        directory = self.directory(task)
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread((directory / "index.html").write_text, html, "utf-8")
        times = [round((shot.start + shot.end) / 2, 3) for shot in result.shots]
        cli = os.environ.get("HAPPAIN_OPENMOTION_HYPERFRAMES") or checked.get("hyperframesCli")
        if not cli:
            raise RuntimeError("Hyperframes path is missing")
        raw = await command(
            binary("node"),
            cli,
            "snapshot",
            str(directory),
            "--output",
            str(directory / "frames"),
            "--at",
            ",".join(map(str, times)),
            "--json",
            cwd=directory,
            timeout=240,
        )
        capture = json.loads(raw)
        frames = []
        paths = capture["frames"].copy()
        for time in times:
            item = min(paths, key=lambda frame: abs(frame["time"] - time))
            paths.remove(item)
            path = Path(item["path"]).resolve()
            if abs(item["time"] - time) > 0.051 or path.parent != (directory / "frames").resolve() or not path.is_file():
                raise RuntimeError("Invalid OpenMotion keyframe")
            frames.append((Path("frames") / path.name).as_posix())
        return {
            "output": {
                **result.model_dump(exclude={"html"}),
                "frames": frames,
                "confidence": timing["confidence"],
                "project_id": pid,
                "version": linked["versionId"],
            }
        }

    async def container(
        self,
        mode: Literal["interactive", "preview", "final"],
        source,
        output,
        task_id,
        image,
    ):
        await asyncio.to_thread(output.mkdir, parents=True, exist_ok=True)
        name = f"happain-video-{task_id}"
        docker = binary("docker")
        args = []
        if hasattr(os, "getuid") and os.getuid() != 0:
            args = ["--user", f"{os.getuid()}:{os.getgid()}", "--env", "HOME=/tmp"]
        try:
            await command(docker, "container", "inspect", name, timeout=20)
        except RuntimeError as exc:
            if "No such" not in str(exc):
                raise
            await command(
                docker,
                "create",
                "--pull=never",
                "--name",
                name,
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--memory=5g",
                "--pids-limit=512",
                "--cpus=3",
                "--tmpfs",
                "/tmp:rw,exec,nosuid,size=2048m",
                "--shm-size=512m",
                "--mount",
                f"type=bind,src={source},dst=/input,readonly",
                "--mount",
                f"type=bind,src={output},dst=/output",
                *args,
                image,
                mode,
                timeout=30,
            )
        status = (await command(docker, "inspect", "-f", "{{.State.Status}}", name)).decode().strip()
        try:
            if status == "created":
                await command(docker, "start", name, timeout=45)
            deadline = 600 if mode == "interactive" else 5400
            code = (await command(docker, "wait", name, timeout=deadline)).decode().strip()
        except TimeoutError:
            await command(docker, "rm", "-f", name, timeout=30)
            raise
        # Cancellation leaves the running container available to the next Gateway.
        try:
            if code != "0":
                try:
                    logs = await command(docker, "logs", "--tail=40", name, timeout=20, merge_stderr=True)
                except RuntimeError as exc:
                    logs = str(exc).encode()
                diagnostics = logs.decode(errors="replace")[-3000:]
                error = f"Video renderer exited with {code}: {diagnostics}"
                if mode == "interactive" and any(
                    marker in diagnostics
                    for marker in (
                        "Module build failed",
                        "Module not found",
                        "Transform failed",
                    )
                ):
                    raise RemotionBuildError(error)
                raise RuntimeError(error)
        finally:
            await command(docker, "rm", name, timeout=20)

    async def remotion(self, state):
        task = state["task"]
        try:
            return await self.build_remotion(task)
        except RemotionBuildError as exc:
            manifest = self.directory(task) / "render-input.json"
            await asyncio.to_thread(manifest.unlink, missing_ok=True)
            try:
                return await self.build_remotion(task, diagnostics=str(exc))
            except RemotionBuildError:
                await asyncio.to_thread(manifest.unlink, missing_ok=True)
                raise

    async def build_remotion(self, task, diagnostics=None):
        directory = self.directory(task)
        project = directory / "input"
        manifest = directory / "render-input.json"
        retry_source = (task["integration"] or {}).get("retry_source")
        if retry_source and not diagnostics and not await asyncio.to_thread(project.exists):
            prior = self.directory({**task, "id": retry_source})
            previous_manifest = prior / manifest.name
            if await asyncio.to_thread(previous_manifest.is_file):
                await asyncio.to_thread(shutil.copytree, prior / "input", project)
                await asyncio.to_thread(shutil.copyfile, previous_manifest, manifest)
        if await asyncio.to_thread(manifest.is_file):
            output = json.loads(await asyncio.to_thread(manifest.read_text, "utf-8"))
            if await asyncio.to_thread(self.hash_inputs, project) != output["files"]:
                raise RuntimeError("Persisted Remotion input changed")
            if not output["components"] and not output["reuse"]:
                entry = await asyncio.to_thread((project / "src/Video.tsx").read_text, "utf-8")
                output["components"] = self.layout_component(entry, output["summary"])
            await self.interactive(task, project, output)
            return {"output": output}
        renderer = (
            (
                await command(
                    binary("docker"),
                    "image",
                    "inspect",
                    "-f",
                    "{{.Id}}",
                    os.getenv("HAPPAIN_VIDEO_RENDER_IMAGE", "happain-video-renderer:0.1"),
                )
            )
            .decode()
            .strip()
        )
        board = await self.previous(task, "storyboard")
        storyboard = await asyncio.to_thread(self.store.get_task, task["inputs"]["storyboard"])
        cached = await asyncio.to_thread(self.store.components, task["owner"], task["ratio"])
        candidates = [item for item in cached if json.loads(item["dependencies"]) == DEPENDENCIES]
        timing = await self.audio_tool(task)
        shots = board["shots"]
        result = await self.model(
            task,
            Remotion,
            (
                "Write a compact Remotion React animation. Video.tsx must default-export the video component. Import {shots} from './shots'; the runtime supplies exact storyboard times and approved "
                "text. Do not reprint the storyboard. Share rendering across all shots. Build a brief, complete TSX implementation, aiming for 2500–4500 characters total. Balance every JSX tag and "
                "avoid nesting deeply. Animate using useCurrentFrame and deterministic CSS or SVG. Props are width, height, fps and durationInFrames. The enclosing composition handles music. You "
                "may create one small reusable default export and list it in components. When a reusable layout fits, import and render it with the declared props. For reuse, copy an exact id from "
                "reusable and import its original name from ./components/Name. Use reuse: [] when no ID fits. Use React, Remotion and the stated local imports only. Never use network, filesystem, "
                "browser storage, package installation or audio APIs. If build diagnostics are supplied, implement a new compact version that avoids the reported errors."
            ),
            {
                "style": board["style"],
                "shot_count": len(shots),
                "example_shots": shots[:3],
                "ratio": task["ratio"],
                "seconds": task["seconds"],
                "shot_fields": list(shots[0]),
                "reusable": [
                    {
                        "id": c["id"],
                        "name": c["name"],
                        "props": json.loads(c["props"]),
                        "tags": json.loads(c["tags"]),
                    }
                    for c in candidates
                ],
                "previous": await self.revision(task),
                "feedback": task["feedback"],
                "build_diagnostics": diagnostics,
            },
        )
        component_imports = set(
            re.findall(
                r"""\bfrom\s*['"]\./components/([A-Z][A-Za-z0-9]*)(?:\.tsx)?['"]""",
                result.source,
            )
        )
        new_names = {item.name for item in result.components}
        available = {}
        for item in candidates:
            available.setdefault(item["name"], item)
        selected = {item["name"]: item for item in candidates if item["id"] in result.reuse}
        reused = [selected.get(name) or available[name] for name in sorted(component_imports - new_names) if name in available]
        if not reused and candidates and set(result.reuse).intersection(item["id"] for item in candidates):
            raise RemotionBuildError("Reuse was requested but Video.tsx did not import the selected component from ./components/Name")
        names = [item.name for item in result.components] + [item["name"] for item in reused]
        if len(set(names)) != len(names):
            raise ValueError("Duplicate Remotion components")
        src = project / "src/components"
        if await asyncio.to_thread(project.exists):
            archived = directory / f"previous-input-{os.urandom(6).hex()}"
            await asyncio.to_thread(project.rename, archived)
        await asyncio.to_thread(src.mkdir, parents=True)
        references = project / "references"
        await asyncio.to_thread(references.mkdir)
        await asyncio.to_thread(
            write_atomically,
            references / "storyboard.json",
            json.dumps(board, ensure_ascii=False),
        )
        await asyncio.to_thread(write_atomically, references / "audio-timeline.json", json.dumps(timing))
        await asyncio.to_thread(
            shutil.copytree,
            self.directory(storyboard) / "frames",
            references / "frames",
        )
        files = {
            "Video.tsx": result.source,
            "shots.ts": "export const shots = " + json.dumps(shots, ensure_ascii=False) + ";\n",
            **{f"components/{item.name}.tsx": item.source for item in result.components},
            **{f"components/{item['name']}.tsx": item["source"] for item in reused},
        }
        for path, source in files.items():
            await asyncio.to_thread((project / "src" / path).write_text, source, "utf-8")
        components = [item.model_dump() for item in result.components]
        if not components and not reused:
            components = self.layout_component(result.source, result.summary)
        width, height = (1080, 1920) if task["ratio"] == "9:16" else (1920, 1080)
        spec = {
            "width": width,
            "height": height,
            "fps": 30,
            "durationInFrames": task["seconds"] * 30,
        }
        await asyncio.to_thread((project / "spec.json").write_text, json.dumps(spec), "utf-8")
        audio = await asyncio.to_thread(self.store.audio, task["owner"], task["bgm"])
        original = directory / "original-audio"
        await asyncio.to_thread(
            original.write_bytes,
            await self.download(task["owner"], audio["audio_document"]),
        )
        try:
            await prepare_audio(original, project / "bgm.wav", timing, task["seconds"])
        finally:
            await asyncio.to_thread(original.unlink, missing_ok=True)
        hashes = await asyncio.to_thread(self.hash_inputs, project)
        output = {
            "summary": result.summary,
            "player": "output/player/index.html",
            "poster": "output/poster.png",
            "components": components,
            "reuse": [{"id": item["id"], "name": item["name"]} for item in reused],
            "dependencies": DEPENDENCIES,
            "files": hashes,
            "renderer": renderer,
        }
        await asyncio.to_thread(write_atomically, manifest, json.dumps(output, ensure_ascii=False))
        await self.interactive(task, project, output)
        return {"output": output}

    @staticmethod
    def layout_component(source, summary):
        # Retain a standalone layout that consumes the current project's storyboard.
        local_imports = re.findall(r"""\bfrom\s*['"](\.[^'"]+)['"]""", source)
        if set(local_imports) != {"./shots"}:
            return []
        return [
            {
                "name": "KnowledgeFilm" + digest(source.encode())[:12],
                "source": re.sub(r"""(\bfrom\s*['"])\./shots(['"])""", r"\g<1>../shots\2", source),
                "props": dict.fromkeys(("width", "height", "fps", "durationInFrames"), "number"),
                "tags": ["storyboard layout", summary],
            }
        ]

    async def interactive(self, task, project, output):
        directory = self.directory(task)
        await self.container("interactive", project, directory / "output", task["id"], output["renderer"])
        if not await asyncio.to_thread(lambda: all((directory / output[key]).is_file() for key in ("player", "poster"))):
            raise RuntimeError("Incomplete Remotion interactive preview")

    @staticmethod
    def hash_inputs(project):
        hashes = {}
        for path in sorted(project.rglob("*")):
            if path.is_file():
                with path.open("rb") as stream:
                    hashes[path.relative_to(project).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
        return hashes

    async def export(self, state):
        task = state["task"]
        version = await asyncio.to_thread(self.store.get_task, task["inputs"]["remotion"])
        source = self.directory(version) / "input"
        hashes = await asyncio.to_thread(self.hash_inputs, source)
        if hashes != version["output"]["files"]:
            raise RuntimeError("Approved source changed")
        output = self.directory(task) / "output"
        movie = output / "video.mp4"
        if not await asyncio.to_thread(movie.is_file) or not await self.valid_movie(task, movie):
            await self.container(task["stage"], source, output, task["id"], version["output"]["renderer"])
        if not await self.valid_movie(task, movie):
            raise RuntimeError("Rendered video failed validation")
        return {
            "output": {
                "video": "output/video.mp4",
                "source_version": version["id"],
                "sha256": (await asyncio.to_thread(self.hash_inputs, output))["video.mp4"],
            }
        }

    async def valid_movie(self, task, movie):
        try:
            data = json.loads(
                await command(
                    binary("ffprobe"),
                    "-v",
                    "error",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(movie),
                )
            )
            video = next(item for item in data["streams"] if item["codec_type"] == "video")
            audio = next(item for item in data["streams"] if item["codec_type"] == "audio")
            small, large = (720, 1280) if task["stage"] == "preview" else (1080, 1920)
            expected = (small, large) if task["ratio"] == "9:16" else (large, small)
            return (video["width"], video["height"]) == expected and video["codec_name"] == "h264" and audio["codec_name"] == "aac" and video["avg_frame_rate"] == "30/1" and abs(float(data["format"]["duration"]) - task["seconds"]) < 0.2
        except (RuntimeError, KeyError, StopIteration, ValueError):
            return False
