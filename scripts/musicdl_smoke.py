"""Search for and verify a single musicdl download in a local smoke test.

Install musicdl==2.9.7 in a separate virtual environment and run this script
with that environment's Python. ffprobe must be available on PATH.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


SOURCES = ("NeteaseMusicClient", "QQMusicClient")


def search_tracks(title, artist, source, work_dir):
    from musicdl.musicdl import MusicClient

    client = MusicClient(
        music_sources=[source],
        init_music_clients_cfg={source: {"work_dir": str(work_dir), "max_retries": 1}},
        clients_threadings={source: 1},
        requests_overrides={source: {"timeout": (5, 12)}},
    )
    return client, client.search(f"{title} {artist}").get(source, [])


def download_track(client, source, track, work_dir):
    downloaded = client.music_clients[source].download(
        song_infos=[track], num_threadings=1, request_overrides=client.requests_overrides[source]
    )
    for item in downloaded:
        path = Path(item.save_path).resolve()
        if not path.is_relative_to(work_dir) or not path.is_file():
            continue
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_name:format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode:
            continue
        metadata = json.loads(result.stdout)
        try:
            duration = float(metadata.get("format", {}).get("duration", 0))
        except (TypeError, ValueError):
            continue
        if metadata.get("streams") and 0 < duration < float("inf"):
            return path, duration
    raise ValueError("Download did not produce a valid audio file.")


def run(args, work_dir):
    sources = SOURCES if args.source is None else (args.source,)
    for source in sources:
        print(f"Searching {source}…", file=sys.stderr, flush=True)
        try:
            client, tracks = search_tracks(args.title, args.artist, source, work_dir)
        except ImportError:
            raise
        except Exception as exc:
            print(f"{source} search failed ({type(exc).__name__}).", file=sys.stderr)
            continue
        if not tracks:
            continue
        for index, track in enumerate(tracks, 1):
            print(f"{index}. {track.song_name} — {track.singers} [{source}]")
        choice = input(
            "Select a track number, Enter for the next source, or q to quit: "
        ).strip()
        if choice == "q":
            return 0
        if not choice:
            continue
        while (
            not choice.isascii()
            or not choice.isdigit()
            or not 1 <= int(choice) <= len(tracks)
        ):
            choice = input("Enter a listed track number, or q to quit: ").strip()
            if choice == "q":
                return 0
        track = tracks[int(choice) - 1]
        try:
            path, duration = download_track(client, source, track, work_dir)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            if source != sources[-1]:
                continue
            return 1
        output_dir = args.output_dir.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / path.name
        with output.open("xb") as stream, path.open("rb") as audio:
            shutil.copyfileobj(audio, stream)
        print(
            json.dumps(
                {
                    "title": track.song_name,
                    "artist": str(track.singers),
                    "source": source,
                    "path": str(output),
                    "seconds": duration,
                },
                ensure_ascii=False,
            )
        )
        return 0
    print("No matching track selected from the available sources.", file=sys.stderr)
    return 1


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("title")
    parser.add_argument("artist")
    parser.add_argument("--source", choices=SOURCES)
    parser.add_argument("--output-dir", type=Path, default=Path(".cache/musicdl-audio"))
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="happain-musicdl-") as directory:
            return run(args, Path(directory).resolve())
    except (EOFError, KeyboardInterrupt):
        print("Download cancelled.", file=sys.stderr)
    except subprocess.TimeoutExpired:
        print("Audio validation timed out.", file=sys.stderr)
    except (ImportError, OSError) as exc:
        print(str(exc), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
