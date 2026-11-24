import argparse
from pathlib import Path
from typing import Protocol, cast

from transformers.trainer_utils import TrainOutput

from shenban.asr.config import load_model_config
from shenban.asr.data import load_selection
from shenban.asr.training.config import TrainingSettings, load_training_settings
from shenban.asr.training.engine import prepare_training
from shenban.asr.training.preflight import PreflightReport
from shenban.records import Record


class TrainerExecution(Protocol):
    def train(self, *, resume_from_checkpoint: str | None = None) -> TrainOutput: ...

    def save_model(self, output_dir: str) -> None: ...

    def save_state(self) -> None: ...


class TrainingResult(Record):
    settings: TrainingSettings
    global_step: int
    training_loss: float
    selected_checkpoint: str | None
    adapter_directory: Path


class Arguments(argparse.Namespace):
    execute: bool
    config: Path
    preflight: Path
    resume_from_checkpoint: Path | None


def main() -> None:
    parser = argparse.ArgumentParser(description="正式训练入口，默认拒绝运行，需要显式 --execute")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--config", type=Path, default=Path("configs/training-lora.json"))
    parser.add_argument("--preflight", type=Path, default=Path("outputs/training-preflight/report.json"))
    parser.add_argument("--resume-from-checkpoint", type=Path)
    args = parser.parse_args(namespace=Arguments())
    if not args.execute:
        parser.error("启动训练须显式传入 --execute；训练前预检使用 scripts/asr/preflight.sh")
    settings = load_training_settings(args.config)
    evidence = PreflightReport.model_validate_json(args.preflight.read_text())
    if (
        evidence.settings != settings
        or evidence.model != load_model_config(settings.model_config_path)
        or evidence.data != load_selection(settings.data_config_path)
    ):
        raise ValueError("训练配置、模型或数据已改变，须重新预检")
    context = prepare_training(settings)
    runner = cast(TrainerExecution, context.trainer)
    result = runner.train(
        resume_from_checkpoint=str(args.resume_from_checkpoint) if args.resume_from_checkpoint else None
    )
    adapter = settings.output_directory / "adapter"
    runner.save_model(str(adapter))
    runner.save_state()
    report = TrainingResult(
        settings=settings,
        global_step=result.global_step,
        training_loss=result.training_loss,
        selected_checkpoint=context.trainer.state.best_model_checkpoint,
        adapter_directory=adapter,
    )
    (settings.output_directory / "result.json").write_text(report.model_dump_json(indent=2) + "\n")
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
