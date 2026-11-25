import argparse
from pathlib import Path
from typing import cast

import torch
from torch import nn
from torch.utils.data import Subset
from transformers import WhisperForConditionalGeneration

from shenban.asr.config import load_model_config
from shenban.asr.data import load_selection, load_split
from shenban.asr.runtime import WhisperRuntime
from shenban.asr.training.config import load_training_settings
from shenban.asr.training.engine import prepare_training
from shenban.records import Record


class PrecisionObservation(Record):
    shared_pipeline_encoder_autocast: tuple[bool, ...]
    trainer_encoder_autocast: tuple[bool, ...]
    explicit_control: bool
    optimizer_created: bool


class Arguments(argparse.Namespace):
    explicit_control: bool


def main() -> None:
    parser = argparse.ArgumentParser(description="对照生成精度范围，仅作诊断，不更新权重")
    parser.add_argument("--explicit-control", action="store_true")
    args = parser.parse_args(namespace=Arguments())
    runtime_states: list[bool] = []
    trainer_states: list[bool] = []

    def shared_hook(_module: nn.Module, _inputs: tuple[object, ...]) -> None:
        runtime_states.append(torch.is_autocast_enabled("cuda"))

    def trainer_hook(_module: nn.Module, _inputs: tuple[object, ...]) -> None:
        trainer_states.append(torch.is_autocast_enabled("cuda"))

    model = load_model_config()
    data = load_selection()
    record = load_split(data, "train")[0]
    runtime = WhisperRuntime(model)
    hook = runtime.model.model.encoder.conv1.register_forward_pre_hook(shared_hook)
    runtime.transcribe([data.manifest.parent / record.audio_path])
    hook.remove()
    context = prepare_training(load_training_settings())
    base = cast(WhisperForConditionalGeneration, context.model.get_base_model())
    hook = base.model.encoder.conv1.register_forward_pre_hook(trainer_hook)
    with torch.autocast("cuda", dtype=torch.float16, enabled=args.explicit_control):
        context.trainer.evaluate(eval_dataset=Subset(context.train_dataset, [0]))
    hook.remove()
    report = PrecisionObservation(
        shared_pipeline_encoder_autocast=tuple(runtime_states),
        trainer_encoder_autocast=tuple(trainer_states),
        explicit_control=args.explicit_control,
        optimizer_created=context.trainer.optimizer is not None,
    )
    output = Path("outputs/precision-diagnosis")
    output.mkdir(parents=True, exist_ok=True)
    name = "explicit-control.json" if args.explicit_control else "native-trainer.json"
    (output / name).write_text(report.model_dump_json(indent=2) + "\n")
    print(report.model_dump_json(indent=2))
    if not all(runtime_states) or not all(trainer_states):
        raise SystemExit("诊断复现：两个生成路径没有处于相同的自动混合精度范围")


if __name__ == "__main__":
    main()
