"""Export V2 to merged BF16 safetensors, bounded by one base shard.
The original model and adapter are read-only. CPU-only, standard LoRA B@A.
"""
import argparse, gc, hashlib, json, os, shutil
from pathlib import Path
import torch
from safetensors import safe_open
from safetensors.torch import save_file
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"models/Qwen3-8B"
def main():
    global ADAPTER, OUT
    parser=argparse.ArgumentParser()
    parser.add_argument("--adapter",required=True)
    parser.add_argument("--output",required=True)
    args=parser.parse_args()
    ADAPTER=(ROOT/"adapters"/args.adapter).resolve()
    OUT=Path(args.output).resolve()
    if ADAPTER.parent != ROOT/"adapters" or not OUT.is_relative_to(ROOT/"auto-jobs"):
        raise ValueError("export outside continuation directories")
    assert (ADAPTER/"complete.ok").is_file()
    report=json.loads((ADAPTER/"report.json").read_text())
    rev=(ROOT/"models/base-revision.txt").read_text().strip()
    assert report["base_revision"]==rev
    config=json.loads((ADAPTER/"adapter_config.json").read_text())
    assert config["peft_type"]=="LORA" and config["r"]==8 and config["lora_alpha"]==16
    assert not config["use_rslora"] and not config["use_dora"] and not config["fan_in_fan_out"]
    assert not config["rank_pattern"] and not config["alpha_pattern"] and not config["modules_to_save"]
    index=json.loads((BASE/"model.safetensors.index.json").read_text())
    weights=index["weight_map"]
    # A failed export is kept for diagnosis, never mistaken for a complete one.
    if OUT.exists():
        raise RuntimeError(f"Output already exists: {OUT}")
    staging=OUT.with_name(OUT.name+".partial")
    staging.mkdir(mode=0o700)
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    torch.manual_seed(0)
    count=0
    used=set()
    with torch.inference_mode(), safe_open(ADAPTER/"adapter_model.safetensors",framework="pt",device="cpu") as lora:
        keys=set(lora.keys())
        for shard in sorted(set(weights.values())):
            print("MERGE",shard,flush=True)
            out={}
            with safe_open(BASE/shard,framework="pt",device="cpu") as source:
                assert set(source.keys())=={k for k,v in weights.items() if v==shard}
                for name in source.keys():
                    w=source.get_tensor(name)
                    prefix="base_model.model."+name.removesuffix(".weight")
                    a,b=prefix+".lora_A.weight",prefix+".lora_B.weight"
                    if a in keys or b in keys:
                        assert a in keys and b in keys and w.dtype==torch.bfloat16
                        A,B=lora.get_tensor(a).float(),lora.get_tensor(b).float()
                        assert A.shape==(8,w.shape[1]) and B.shape==(w.shape[0],8)
                        delta=(B@A)*2.0
                        merged=(w.float()+delta).to(w.dtype)
                        assert torch.isfinite(merged).all() and not torch.equal(merged,w)
                        out[name]=merged
                        used.update((a,b)); count+=1
                        del A,B,delta,merged
                    else:out[name]=w
                save_file(out,staging/shard,metadata={"format":"pt"})
                out.clear()
            del w
            gc.collect()
        assert used==keys and count==72, (len(used),len(keys),count)
    for name in ["config.json","generation_config.json","tokenizer.json","tokenizer_config.json","vocab.json","merges.txt","model.safetensors.index.json","LICENSE","README.md"]:
        shutil.copy2(BASE/name,staging/name)
    (staging/"mila-merge.json").write_text(json.dumps({"base_revision":rev,"adapter":ADAPTER.name,"merged_tensors":count,"scale":2,"adapter_sha256":hashlib.sha256((ADAPTER/"adapter_model.safetensors").read_bytes()).hexdigest()},indent=2)+"\n")
    staging.rename(OUT)
    print("MERGE COMPLETE", count, OUT, flush=True)
if __name__=="__main__":main()
