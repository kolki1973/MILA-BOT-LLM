"""CPU tokenizer audit; no model, no CUDA allocation."""
import json,sys
from pathlib import Path
from transformers import AutoTokenizer
root=Path(__file__).resolve().parents[1]
src,dst=map(Path,sys.argv[1:])
tok=AutoTokenizer.from_pretrained(root/"models/Qwen3-8B",local_files_only=True,trust_remote_code=False)
accepted=[];omitted=[]
for split,rows in json.loads(src.read_text()).items():
    for row in rows:
        prompt=tok.apply_chat_template(row["messages"][:2],tokenize=True,add_generation_prompt=True,enable_thinking=False)
        target=tok.encode(row["messages"][2]["content"],add_special_tokens=False)
        anchor=row["meta"]["anchor"];n=len(prompt)+len(target)+1
        (accepted if n<=1536 else omitted).append(anchor if n<=1536 else {"anchor":anchor,"tokens":n})
dst.write_text(json.dumps({"accepted":accepted,"overlength":omitted},indent=2)+"\n")
print("Token audit:",len(accepted),"accepted,",len(omitted),"overlength",flush=True)
