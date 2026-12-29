#!/usr/bin/env python3
"""Create narrated English and Serbian executive demos from shelfsense-mvp-walkthrough.mp4.

Run with an isolated tool environment (zero pollution to backend/vision .venv):
    uv run --no-project --with gTTS python scripts/narrate_walkthrough.py
"""
from __future__ import annotations

import argparse
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SceneCue:
    name: str
    start_sec: float
    slot_end_sec: float
    text_en: str
    text_sr: str


# Timestamped to match recordings/shelfsense-mvp-walkthrough.mp4 (63.28s, 1280x720)
SCENES: tuple[SceneCue, ...] = (
    SceneCue(
        name="01_intro",
        start_sec=0.3,
        slot_end_sec=5.6,
        text_en="ShelfSense: local retail CCTV analytics on one store PC.",
        text_sr="ShelfSense: lokalna analitika polica na jednom računaru.",
    ),
    SceneCue(
        name="02_overview",
        start_sec=5.8,
        slot_end_sec=13.7,
        text_en=(
            "Demo Overview shows live simulation, store timezone, and offline gaps—never zero."
        ),
        text_sr=(
            "Pregled prikazuje simulaciju, vremensku zonu i prekide kamere—nikad kao nulu."
        ),
    ),
    SceneCue(
        name="03_zones",
        start_sec=13.9,
        slot_end_sec=19.6,
        text_en="Zones maps stops over three seconds and engaged visits over fifteen.",
        text_sr="Zone mere zaustavljanja preko tri i zadržavanja preko petnaest sekundi.",
    ),
    SceneCue(
        name="04_sales",
        start_sec=19.9,
        slot_end_sec=25.6,
        text_en="Sales dry-runs POS CSVs and compares attention with units sold.",
        text_sr="Prodaja proverava CSV i poredi pažnju sa prodajom po zoni.",
    ),
    SceneCue(
        name="05_promotions",
        start_sec=25.9,
        slot_end_sec=33.6,
        text_en=(
            "Rules block promos on empty Party Snacks, flag Premium Coffee, and require owner approval."
        ),
        text_sr=(
            "Pravila blokiraju akciju za prazne grickalice, izdvajaju kafu i traže odobrenje vlasnika."
        ),
    ),
    SceneCue(
        name="06_settings",
        start_sec=33.9,
        slot_end_sec=37.9,
        text_en="Settings enforces thirty-day purge and legal signage.",
        text_sr="Podešavanja brišu podatke posle trideset dana.",
    ),
    SceneCue(
        name="07_live_stream",
        start_sec=38.2,
        slot_end_sec=49.6,
        text_en=(
            "In the real sandbox store, blurred video streams from RAM only. "
            "Even with HUD overlays off, person blur stays locked on."
        ),
        text_sr=(
            "U realnoj prodavnici, zamućeni video ide samo iz RAM memorije. "
            "I bez grafike, zamućivanje osoba ostaje stalno uključeno."
        ),
    ),
    SceneCue(
        name="08_cameras",
        start_sec=49.9,
        slot_end_sec=55.6,
        text_en="Setup saves blurred frames with entrance lines and shelf zones.",
        text_sr="Podešavanje kamera čuva zamućene snimke sa zonama ulaza i polica.",
    ),
    SceneCue(
        name="09_alerts",
        start_sec=55.9,
        slot_end_sec=62.9,
        text_en=(
            "Live alerts deliver blurred crops when shelves empty—zero raw video stored."
        ),
        text_sr=(
            "Upozorenja šalju zamućeni snimak prazne police, bez sirovog videa."
        ),
    ),
)


def _ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def _synthesize_gtts(text: str, lang: str, out_mp3: Path) -> None:
    try:
        from gtts import gTTS  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(
            "gTTS is required. Run with: uv run --no-project --with gTTS python scripts/narrate_walkthrough.py"
        ) from exc
    kwargs = {"text": text, "lang": lang, "slow": False}
    if lang == "en":
        kwargs["tld"] = "com"
    gTTS(**kwargs).save(str(out_mp3))


def _atempo_chain(factor: float) -> str:
    """Build valid ffmpeg atempo filter chain (each stage in [0.5, 2.0])."""
    parts: list[float] = []
    remaining = factor
    while remaining > 2.0:
        parts.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        parts.append(0.5)
        remaining /= 0.5
    parts.append(remaining)
    return ",".join(f"atempo={p:.4f}" for p in parts)


def _generate_ambient_bed(out_wav: Path, duration_sec: float, sample_rate: int = 48000) -> None:
    """Synthesize a clean, royalty-free stereo ambient tech pad WAV in pure Python."""
    total_samples = int(math.ceil(duration_sec * sample_rate))
    # Gentle warm Cmaj9 / Am9 harmonic pad chords changing slowly over ~16s
    chords = (
        (130.81, 196.00, 246.94, 293.66),  # Cmaj9
        (110.00, 164.81, 220.00, 261.63),  # Am7
        (87.31, 130.81, 174.61, 220.00),   # Fmaj7
        (98.00, 146.83, 196.00, 246.94),   # G6
    )
    fade_in = 2.0 * sample_rate
    fade_out = 2.5 * sample_rate
    chord_len = 16.0 * sample_rate

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)

        chunk_size = 4096
        two_pi = 2.0 * math.pi
        for start in range(0, total_samples, chunk_size):
            end = min(total_samples, start + chunk_size)
            frames = bytearray((end - start) * 4)
            offset = 0
            for idx in range(start, end):
                t = idx / sample_rate
                chord_pos = (idx % int(chord_len * len(chords))) / chord_len
                c0 = int(chord_pos) % len(chords)
                c1 = (c0 + 1) % len(chords)
                blend = chord_pos - int(chord_pos)
                # Smooth crossfade in the final 25% of each chord
                if blend < 0.75:
                    w0, w1 = 1.0, 0.0
                else:
                    u = (blend - 0.75) / 0.25
                    w1 = 0.5 - 0.5 * math.cos(math.pi * u)
                    w0 = 1.0 - w1

                lfo = 0.85 + 0.15 * math.sin(two_pi * 0.14 * t)
                left = 0.0
                right = 0.0
                for f0, f1 in zip(chords[c0], chords[c1]):
                    left += w0 * math.sin(two_pi * f0 * t) + w1 * math.sin(two_pi * f1 * t)
                    # Slight stereo detune for width
                    right += w0 * math.sin(two_pi * (f0 * 1.003) * t + 0.4) + w1 * math.sin(
                        two_pi * (f1 * 1.003) * t + 0.4
                    )

                env = lfo
                if idx < fade_in:
                    env *= idx / fade_in
                elif idx > total_samples - fade_out:
                    env *= max(0.0, (total_samples - idx) / fade_out)

                sl = max(-32767, min(32767, int((left * 0.16) * env * 32767)))
                sr = max(-32767, min(32767, int((right * 0.16) * env * 32767)))
                struct.pack_into("<hh", frames, offset, sl, sr)
                offset += 4
            wf.writeframes(frames)


def _volumedetect(media_path: Path) -> tuple[str, str]:
    proc = subprocess.run(
        ["ffmpeg", "-i", str(media_path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    mean_v = "n/a"
    max_v = "n/a"
    for line in proc.stderr.splitlines():
        if "mean_volume:" in line:
            mean_v = line.split("mean_volume:", 1)[1].strip()
        elif "max_volume:" in line:
            max_v = line.split("max_volume:", 1)[1].strip()
    return mean_v, max_v


def build_language_demo(
    *,
    input_mp4: Path,
    video_duration: float,
    lang: str,
    out_mp4: Path,
    ambient_wav: Path,
    music_db: float,
    base_tempo: float,
    work_dir: Path,
) -> bool:
    """Render one narrated MP4 and return True if all scenes fit cleanly without clipping."""
    lang_dir = work_dir / lang
    lang_dir.mkdir(parents=True, exist_ok=True)

    fitted_paths: list[Path] = []
    delays_ms: list[int] = []
    max_tempo = 1.0
    min_margin = 999.0

    print(f"\n=== Narration Audit: {lang.upper()} -> {out_mp4.name} ===")
    print(f"{'Scene':<16} {'Start':>6} {'Raw(s)':>7} {'Tempo':>6} {'Fit(s)':>7} {'End':>6} {'SlotEnd':>8} {'Margin':>7}")
    for idx, cue in enumerate(SCENES):
        text = cue.text_en if lang == "en" else cue.text_sr
        raw_mp3 = lang_dir / f"{cue.name}_raw.mp3"
        trimmed_wav = lang_dir / f"{cue.name}_trim.wav"
        fit_wav = lang_dir / f"{cue.name}_fit.wav"
        _synthesize_gtts(text, lang, raw_mp3)
        # Strip leading/trailing silence FIRST so tempo matches true speech length
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(raw_mp3),
                "-af",
                "silenceremove=start_periods=1:start_threshold=-42dB:stop_periods=-1:stop_threshold=-45dB:stop_duration=0.14",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(trimmed_wav),
            ],
            check=True,
        )
        raw_dur = _ffprobe_duration(trimmed_wav)

        slot_end = min(cue.slot_end_sec, video_duration - 0.30)
        available = max(0.5, slot_end - cue.start_sec - 0.15)
        tempo = max(base_tempo, raw_dur / available)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(trimmed_wav),
                "-af",
                f"{_atempo_chain(tempo)},apad=pad_dur=0.04",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(fit_wav),
            ],
            check=True,
        )
        fit_dur = _ffprobe_duration(fit_wav)
        end_sec = cue.start_sec + fit_dur
        margin = slot_end - end_sec
        max_tempo = max(max_tempo, tempo)
        min_margin = min(min_margin, margin)
        print(
            f"{cue.name:<16} {cue.start_sec:6.2f} {raw_dur:7.2f} {tempo:6.2f} {fit_dur:7.2f} "
            f"{end_sec:6.2f} {slot_end:8.2f} {margin:7.2f}"
        )
        fitted_paths.append(fit_wav)
        delays_ms.append(int(round(cue.start_sec * 1000)))

    # Assemble voice track + ducked ambient pad + mux cleanly onto original H.264 stream
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(input_mp4), "-i", str(ambient_wav)]
    for wav in fitted_paths:
        cmd.extend(["-i", str(wav)])

    filter_parts: list[str] = []
    voice_labels: list[str] = []
    for i, d_ms in enumerate(delays_ms):
        in_idx = i + 2
        lbl = f"v{i}"
        filter_parts.append(f"[{in_idx}:a]adelay={d_ms}|{d_ms},asetpts=PTS-STARTPTS[{lbl}]")
        voice_labels.append(f"[{lbl}]")

    filter_parts.append(
        "".join(voice_labels)
        + f"amix=inputs={len(voice_labels)}:duration=longest:normalize=0,"
        + "highpass=f=80,acompressor=threshold=-22dB:ratio=3.5:attack=6:release=110,"
        + f"volume=2.2,apad=whole_dur={video_duration:.3f},atrim=0:{video_duration:.3f},"
        + "asplit=2[voice_sc][voice_mix]"
    )
    filter_parts.append(
        f"[1:a]lowpass=f=650,volume={music_db:.1f}dB,atrim=0:{video_duration:.3f}[amb_pre]"
    )
    filter_parts.append(
        "[amb_pre][voice_sc]sidechaincompress=threshold=0.015:ratio=6:attack=40:release=450[amb_duck]"
    )
    filter_parts.append(
        "[voice_mix][amb_duck]amix=inputs=2:duration=first:normalize=0,"
        f"alimiter=limit=0.89,atrim=0:{video_duration:.3f}[aout]"
    )

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-shortest",
            str(out_mp4),
        ]
    )
    subprocess.run(cmd, check=True)

    mean_v, max_v = _volumedetect(out_mp4)
    out_dur = _ffprobe_duration(out_mp4)
    size_bytes = out_mp4.stat().st_size
    print(
        f"Output: {out_mp4} | {size_bytes} bytes ({size_bytes / 1048576:.2f} MB) | "
        f"dur={out_dur:.2f}s | mean={mean_v} | max={max_v} | max_tempo={max_tempo:.2f}x | min_margin={min_margin:.2f}s"
    )
    return (min_margin >= 0.10) and (max_tempo <= 1.35)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add synced EN & SR executive voiceovers to ShelfSense walkthrough MP4.")
    parser.add_argument("--input", type=Path, default=Path("recordings/shelfsense-mvp-walkthrough.mp4"))
    parser.add_argument("--out-dir", type=Path, default=Path("recordings"))
    parser.add_argument("--langs", default="en,sr", help="Comma-separated languages (en,sr)")
    parser.add_argument("--music-db", type=float, default=-26.0, help="Ambient pad level in dB before ducking")
    parser.add_argument("--base-tempo", type=float, default=1.06, help="Baseline speech tempo multiplier")
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary TTS MP3/WAV files")
    args = parser.parse_args(argv)

    if not args.input.is_file():
        raise SystemExit(f"Input walkthrough video not found: {args.input}")

    video_duration = _ffprobe_duration(args.input)
    langs = [x.strip().lower() for x in args.langs.split(",") if x.strip()]
    for lang in langs:
        if lang not in ("en", "sr"):
            raise SystemExit(f"Unsupported language '{lang}' (expected 'en' or 'sr')")

    tmp_dir = Path(tempfile.mkdtemp(prefix="shelfsense_narrate_"))
    try:
        ambient_wav = tmp_dir / "ambient_pad.wav"
        _generate_ambient_bed(ambient_wav, duration_sec=video_duration + 0.5)
        all_ok = True
        for lang in langs:
            out_mp4 = args.out_dir / f"shelfsense-demo-{lang}.mp4"
            ok = build_language_demo(
                input_mp4=args.input,
                video_duration=video_duration,
                lang=lang,
                out_mp4=out_mp4,
                ambient_wav=ambient_wav,
                music_db=args.music_db,
                base_tempo=args.base_tempo,
                work_dir=tmp_dir,
            )
            all_ok = all_ok and ok
        if not all_ok:
            print("WARNING: One or more scenes exceeded preferred tempo/margin bounds.", file=sys.stderr)
            return 2
    finally:
        if args.keep_temp:
            print(f"Temp files kept at: {tmp_dir}")
        else:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
