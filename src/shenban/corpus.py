import io
import re
import shutil
import tempfile
import wave
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import cast
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZipInfo

from shenban.audio import inspect_audio
from shenban.records import AuditSummary, Finding, Group, Partition, Sample, Speaker, Split, Subset, Transcript


def system_file(name: str) -> bool:
    return any(part.startswith(".") or part == "__MACOSX" for part in PurePosixPath(name).parts)


def read_ratings(outer: ZipFile) -> dict[str, float]:
    name = next((name for name in outer.namelist() if name.endswith("/Intelligibility.xlsx")), None)
    if name is None:
        return {}
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with ZipFile(io.BytesIO(outer.read(name))) as book:
        shared = ["".join(item.itertext()) for item in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        ratings: dict[str, float] = {}
        for row in ET.fromstring(book.read("xl/worksheets/sheet1.xml")).iter(namespace + "row"):
            values: list[str] = []
            for cell in row:
                if not re.fullmatch(r"[AB]\d+", cell.get("r", "")):
                    continue
                value = cell.find(namespace + "v")
                content = value.text if value is not None and value.text else ""
                values.append(shared[int(content)] if cell.get("t") == "s" and content else content)
            if len(values) == 2 and re.fullmatch(r"D[FM]\d{4}", values[0].strip()):
                ratings[values[0].strip()] = float(values[1])
        return ratings


def read_transcripts(inner: ZipFile, findings: list[Finding]) -> dict[str, Transcript]:
    transcripts: dict[str, Transcript] = {}
    for entry in inner.infolist():
        if entry.is_dir() or system_file(entry.filename) or not entry.filename.endswith("/label.txt"):
            continue
        for number, line in enumerate(inner.read(entry).decode("utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            fields = line.split(maxsplit=1)
            if len(fields) != 2 or not fields[1].strip():
                findings.append(Finding(code="invalid_transcript", location=entry.filename, detail=str(number)))
                continue
            sample_id, text = fields
            if sample_id in transcripts:
                findings.append(Finding(code="duplicate_transcript", location=entry.filename, detail=sample_id))
                continue
            transcripts[sample_id] = Transcript(
                sample_id=sample_id, text=text.strip(), member=entry.filename, line=number
            )
    return transcripts


def inspect_sample(
    inner: ZipFile,
    entry: ZipInfo,
    outer_name: str,
    transcripts: dict[str, Transcript],
    ratings: dict[str, float],
    output: Path,
) -> Sample:
    path = PurePosixPath(entry.filename)
    parts = path.parts
    if len(parts) < 5 or parts[0] not in ("Control", "Uncontrol") or parts[1] not in ("train", "dev", "test"):
        raise ValueError(f"未知语料路径：{path}")
    if not re.fullmatch(r"[CD][FM]\d{4}_\d{4}", path.stem) or path.parent.name != path.stem.split("_")[0]:
        raise ValueError(f"说话者与样本标识不符：{path}")
    group = cast(Group, parts[0])
    split = cast(Split, parts[1])
    subset = cast(Subset, parts[2] if parts[2] in ("enrollment", "eval") else "main")
    speaker = path.parent.name
    transcript = transcripts.get(path.stem)
    errors: list[str] = [] if transcript is not None else ["missing_transcript"]
    if transcript and transcript.member.partition("/transcript/")[0] != entry.filename.partition("/wav/")[0]:
        errors.append("transcript_partition_mismatch")
    warnings: list[str] = []
    stats = None
    audio_path = None
    try:
        payload = inner.read(entry)
        stats = inspect_audio(payload)
        if stats.zero_sample_ratio == 1:
            errors.append("silent_audio")
        if stats.clipped_sample_ratio > 0.001:
            warnings.append("clipping_review")
        if stats.low_energy_frame_ratio > 0.8:
            warnings.append("low_energy_review")
        if stats.sample_rate != 16000 or stats.channels != 1:
            warnings.append("format_conversion_required")
        if stats.duration_seconds > 30:
            warnings.append("exceeds_model_window")
        audio_path = f"audio/{group}/{path.name}"
        destination = output / audio_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            errors.append("duplicate_audio_destination")
        else:
            destination.write_bytes(payload)
    except (ValueError, EOFError, wave.Error, BadZipFile) as error:
        errors.append(f"invalid_audio:{type(error).__name__}:{error}")
    return Sample(
        group=group,
        split=split,
        subset=subset,
        speaker_id=speaker,
        sample_id=path.stem,
        outer_member=outer_name,
        audio_member=entry.filename,
        audio_path=audio_path,
        transcript=transcript,
        intelligibility=ratings.get(speaker),
        audio=stats,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def summarize(archive: Path, samples: list[Sample], ignored: int, rows: int, findings: list[Finding]) -> AuditSummary:
    partitions: defaultdict[tuple[Group, Split, Subset], list[Sample]] = defaultdict(list)
    speakers: defaultdict[tuple[Group, str], list[Sample]] = defaultdict(list)
    for sample in samples:
        partitions[sample.group, sample.split, sample.subset].append(sample)
        speakers[sample.group, sample.speaker_id].append(sample)
    for (group, speaker), entries in speakers.items():
        if len({entry.split for entry in entries}) > 1:
            findings.append(Finding(code="speaker_leakage", location=group, detail=speaker))
        if group == "Uncontrol" and entries[0].intelligibility is None:
            findings.append(Finding(code="missing_intelligibility", location=group, detail=speaker))
    return AuditSummary(
        archive_name=archive.name,
        archive_bytes=archive.stat().st_size,
        samples=len(samples),
        eligible=sum(sample.eligible for sample in samples),
        ignored_files=ignored,
        transcript_rows=rows,
        unique_reference_texts=len({s.transcript.text for s in samples if s.transcript}),
        duration_seconds=sum(s.audio.duration_seconds for s in samples if s.audio),
        partitions=tuple(
            Partition(
                group=group,
                split=split,
                subset=subset,
                samples=len(entries),
                speakers=tuple(sorted({s.speaker_id for s in entries})),
                duration_seconds=sum(s.audio.duration_seconds for s in entries if s.audio),
                eligible=sum(s.eligible for s in entries),
            )
            for (group, split, subset), entries in sorted(partitions.items())
        ),
        speakers=tuple(
            Speaker(
                group=group,
                speaker_id=speaker,
                split=entries[0].split,
                samples=len(entries),
                duration_seconds=sum(s.audio.duration_seconds for s in entries if s.audio),
                intelligibility=entries[0].intelligibility,
            )
            for (group, speaker), entries in sorted(speakers.items())
        ),
        findings=tuple(findings),
    )


def audit_corpus(archive: Path, output: Path) -> AuditSummary:
    if output.exists():
        raise ValueError("审计输出目录已存在，请使用新的版本目录")
    output.mkdir(parents=True)
    samples: list[Sample] = []
    findings: list[Finding] = []
    ignored = 0
    rows = 0
    with ZipFile(archive) as outer, (output / "ignored.tsv").open("w") as ignored_log:
        ratings = read_ratings(outer)
        names = [name for name in outer.namelist() if name.endswith(("/Control.zip", "/Uncontrol.zip"))]
        if not names:
            raise ValueError("没有找到 MDSC 内层语料压缩包")
        for name in sorted(names):
            with tempfile.TemporaryFile() as temporary:
                with outer.open(name) as stream:
                    shutil.copyfileobj(stream, temporary)
                temporary.seek(0)
                with ZipFile(temporary) as inner:
                    transcripts = read_transcripts(inner, findings)
                    rows += len(transcripts)
                    seen: set[str] = set()
                    for entry in inner.infolist():
                        if entry.is_dir():
                            continue
                        if system_file(entry.filename):
                            ignored += 1
                            ignored_log.write(f"{name}!{entry.filename}\tsystem_file\n")
                            continue
                        if not entry.filename.lower().endswith(".wav"):
                            continue
                        sample = inspect_sample(inner, entry, name, transcripts, ratings, output)
                        if sample.sample_id in seen:
                            findings.append(Finding(code="duplicate_sample_id", location=name, detail=sample.sample_id))
                        seen.add(sample.sample_id)
                        samples.append(sample)
                        if len(samples) % 1000 == 0:
                            print(f"已审计 {len(samples)} 条录音", flush=True)
                    for orphan in sorted(transcripts.keys() - seen):
                        findings.append(Finding(code="orphan_transcript", location=name, detail=orphan))
    summary = summarize(archive, samples, ignored, rows, findings)
    with (output / "manifest.jsonl").open("w") as manifest:
        for sample in samples:
            manifest.write(sample.model_dump_json() + "\n")
    (output / "summary.json").write_text(summary.model_dump_json(indent=2) + "\n")
    return summary
