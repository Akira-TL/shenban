import shutil
import urllib.request
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from shenban.asr.config import ModelConfig


class Card(BaseModel):
    model_config = ConfigDict(extra="ignore")
    license: str


class RepositoryFile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    rfilename: str


class Repository(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    sha: str
    cardData: Card
    siblings: tuple[RepositoryFile, ...]


def main() -> None:
    config_path = Path("configs/whisper-small.json")
    if config_path.exists():
        config = ModelConfig.model_validate_json(config_path.read_text())
        revision = config.revision
    else:
        revision = "main"
    url = f"https://huggingface.co/api/models/openai/whisper-small/revision/{revision}"
    with urllib.request.urlopen(url, timeout=60) as response:
        repository = Repository.model_validate_json(response.read())
    if repository.id != "openai/whisper-small" or repository.cardData.license != "apache-2.0":
        raise ValueError("模型身份或许可与选型不符")
    config = ModelConfig(revision=repository.sha)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(config.model_dump_json(indent=2) + "\n")
    directory = config.local_directory
    directory.mkdir(parents=True, exist_ok=True)
    allowed = {
        "model.safetensors",
        "config.json",
        "generation_config.json",
        "preprocessor_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "vocab.json",
        "merges.txt",
        "normalizer.json",
        "added_tokens.json",
        "special_tokens_map.json",
        "README.md",
    }
    names = {entry.rfilename for entry in repository.siblings} & allowed
    if not {"model.safetensors", "config.json", "preprocessor_config.json"}.issubset(names):
        raise ValueError("模型缺少约定的权重或处理器文件")
    for name in sorted(names):
        destination = directory / name
        if destination.exists():
            print(f"复用已有模型文件：{name}", flush=True)
            continue
        source = f"https://huggingface.co/{config.repo_id}/resolve/{config.revision}/{name}"
        print(f"下载：{name}，版本 {config.revision}", flush=True)
        temporary = destination.with_suffix(destination.suffix + ".part")
        with urllib.request.urlopen(source, timeout=120) as response, temporary.open("wb") as output:
            shutil.copyfileobj(response, output, length=1024 * 1024)
        temporary.replace(destination)
    (directory / "source.json").write_text(config.model_dump_json(indent=2) + "\n")
    print(f"模型已固定：{config_path}", flush=True)


if __name__ == "__main__":
    main()
