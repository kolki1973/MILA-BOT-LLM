"""Restore immutable release seed without replacing any user's learning database."""
from pathlib import Path
import gzip,hashlib,shutil,json
ROOT=Path(__file__).resolve().parents[1]
SEED=ROOT/"seed"
def restore(src,dst,compressed=False):
    if dst.exists():return
    dst.parent.mkdir(parents=True,exist_ok=True)
    tmp=dst.with_suffix(dst.suffix+".installing")
    with (gzip.open(src,"rb") if compressed else src.open("rb")) as source,tmp.open("wb") as target:
        shutil.copyfileobj(source,target)
    tmp.rename(dst)
def main():
    restore(SEED/"brain.sqlite3.gz",ROOT/"experience/live/independent.sqlite3",True)
    data=ROOT/"training/data-v003"
    for split in ("train","eval"):
        restore(SEED/(split+".jsonl.gz"),data/(split+".jsonl"),True)
    restore(SEED/"manifest.json",data/"manifest.json")
    for n,digest in json.loads((data/"manifest.json").read_text())["sha256"].items():
        with (data/n).open("rb") as f:assert hashlib.file_digest(f,"sha256").hexdigest()==digest
    adapter=ROOT/"training/adapters/pilot-v003/adapter_model.safetensors"
    digest=(SEED/"adapter.sha256").read_text().strip()
    if not adapter.exists():
        tmp=adapter.with_suffix(".installing")
        parts=sorted((SEED/"adapter-parts").glob("part-*"))
        if len(parts)!=15:raise RuntimeError("Adapter parts missing; clone the complete repository")
        with tmp.open("wb") as target:
            for part in parts:
                with part.open("rb") as source:shutil.copyfileobj(source,target)
        with tmp.open("rb") as f:assert hashlib.file_digest(f,"sha256").hexdigest()==digest
        tmp.rename(adapter)
    with adapter.open("rb") as f:assert hashlib.file_digest(f,"sha256").hexdigest()==digest
if __name__=="__main__":main()
