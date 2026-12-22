"""Download the English-to-Chinese Argos model from its official package index."""
from hashlib import sha256
from pathlib import Path
import shutil
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parent / "data/translation"
NAME = "translate-en_zh-1_9"
URL = "https://argos-net.com/v1/" + NAME + ".argosmodel"
HASH = "433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab"
FILES = ("sentencepiece.model", "model/config.json", "model/shared_vocabulary.json", "model/model.bin")

if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    archive = ROOT / (NAME + ".argosmodel")
    if not archive.exists() or sha256(archive.read_bytes()).hexdigest() != HASH:
        with urlopen(Request(URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=90) as source:
            with archive.open("wb") as target:
                shutil.copyfileobj(source, target)
    if sha256(archive.read_bytes()).hexdigest() != HASH:
        raise SystemExit("模型校验失败")
    with zipfile.ZipFile(archive) as model:
        for file in FILES:
            name = NAME + "/" + file
            destination = ROOT / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            with model.open(name) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)
    print("英译中模型已就绪")
