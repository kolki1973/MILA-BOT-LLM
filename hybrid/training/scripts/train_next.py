"""Versioned continuation QLoRA with fixed production JSON schema; no automatic deployment."""
import argparse, contextlib, hashlib, json, math, os, random, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def read_data(directory):
    manifest=json.loads((directory/'manifest.json').read_text())
    for name,digest in manifest['sha256'].items():
        assert hashlib.sha256((directory/name).read_bytes()).hexdigest()==digest, name
    split=[]
    for name in ('train','eval'):
        rows=[json.loads(line) for line in (directory/f'{name}.jsonl').read_text().splitlines()]
        assert rows and len(rows)==manifest[name]
        for row in rows:
            msg=row['messages']; meta=row['meta']
            assert [x['role'] for x in msg]==['system','user','assistant']
            assert meta['split']==name
            assert 'literal key "candidate"' in msg[0]['content']
            label=json.loads(msg[-1]['content'])['candidate']
            assert type(label)==int and label==meta['label'] and label in meta['candidates']
            assert list(map(int,json.loads(msg[1]['content'])['options']))==meta['candidates']
        split.append(rows)
    assert {r['meta']['source'] for r in split[0]}.isdisjoint(r['meta']['source'] for r in split[1])
    def identity(r):
        u=json.loads(r['messages'][1]['content']);u.pop('turn',None);return json.dumps(u,sort_keys=True)
    a={identity(r) for r in split[0]};b={identity(r) for r in split[1]}
    assert len(a)==len(split[0]) and len(b)==len(split[1]) and not a&b
    return manifest,*split

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check-data',action='store_true')
    parser.add_argument('--learning-rate',type=float,default=5e-5)
    parser.add_argument('--epochs',type=int,choices=[1,2],default=1)
    parser.add_argument('--gradient-accumulation',type=int,choices=[1,2,4,8],default=4)
    parser.add_argument('--max-length',type=int,choices=[1536,2048,3072],default=2048)
    parser.add_argument('--output',required=True)
    parser.add_argument('--parent',default='pilot-v002')
    parser.add_argument('--data-dir',required=True)
    args=parser.parse_args()
    if not 0 < args.learning_rate <= 5e-5:raise ValueError('learning rate outside permitted range')
    for name in (args.output,args.parent,args.data_dir):
        if not name or not name.replace('-','').replace('_','').isalnum():
            raise ValueError('Unsafe local directory name')
    if args.output == args.parent:
        raise ValueError('Parent adapter must not be overwritten')
    parent=ROOT/'adapters'/args.parent
    if not (parent/'complete.ok').is_file():
        raise ValueError('Parent adapter is not complete')
    previous_report=json.loads((parent/'report.json').read_text())
    if previous_report['base_revision'] != (ROOT/'models/base-revision.txt').read_text().strip():
        raise ValueError('Parent/base revision mismatch')
    directory=ROOT/args.data_dir
    manifest,train,eval_rows=read_data(directory)
    print(f"Validated {len(train)} train and {len(eval_rows)} eval; archived {manifest.get('historical_audit',0)}",flush=True)
    if args.check_data:return
    import torch
    import torch.nn.functional as F
    from transformers import AutoModelForCausalLM,AutoTokenizer,BitsAndBytesConfig
    from peft import PeftModel, prepare_model_for_kbit_training
    from collections import Counter, defaultdict
    import sys
    sys.dont_write_bytecode=True
    sys.path.insert(0,str(ROOT.parent))
    from advisor.qwen import decode_candidate
    import inspect
    if not torch.cuda.is_available():raise RuntimeError('No CUDA GPU')
    free,total=torch.cuda.mem_get_info()
    print('GPU:',torch.cuda.get_device_name(), 'free MiB',free//2**20, 'total MiB',total//2**20,flush=True)
    if free < 10*2**30:raise RuntimeError('Not enough free VRAM; stop bot and other GPU workloads')
    if not torch.cuda.is_bf16_supported():raise RuntimeError('BF16 unavailable')
    if not args.output.replace('-','').replace('_','').isalnum():raise ValueError('unsafe output name')
    out=ROOT/'adapters'/args.output
    if out.exists():raise FileExistsError(out)
    out.mkdir()
    seed=3542;random.seed(seed);torch.manual_seed(seed);torch.cuda.manual_seed_all(seed)
    base=ROOT/'models/Qwen3-8B'
    tok=AutoTokenizer.from_pretrained(base,local_files_only=True,trust_remote_code=False)
    eos=tok.convert_tokens_to_ids('<|im_end|>')
    assert isinstance(eos,int) and eos!=tok.unk_token_id
    def encode(row):
        return tok.apply_chat_template(row['messages'][:2],tokenize=True,add_generation_prompt=True,enable_thinking=False)
    def answer(n):
        return tok.encode(json.dumps({'candidate':n},separators=(',',':')),add_special_tokens=False)+[eos]
    tr=[(row,encode(row)) for row in train]
    ev=[(row,encode(row)) for row in eval_rows]
    lengths=[len(ids)+len(answer(r['meta']['label'])) for r,ids in tr]
    print('Training token lengths:',min(lengths),max(lengths),'evaluation max prompt:',max(len(ids) for _,ids in ev),flush=True)
    if max(lengths)>args.max_length:raise ValueError('Training example exceeds context budget; no truncation performed')
    if max(len(ids) for _,ids in ev)>3072:raise ValueError('Evaluation prompt too long')
    model=AutoModelForCausalLM.from_pretrained(base,local_files_only=True,trust_remote_code=False,device_map={'':0},torch_dtype=torch.bfloat16,attn_implementation='sdpa',quantization_config=BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',bnb_4bit_use_double_quant=True,bnb_4bit_compute_dtype=torch.bfloat16))
    assert 'logits_to_keep' in inspect.signature(model.forward).parameters, 'Selective answer-logits API unavailable'
    model.config.use_cache=False
    model=prepare_model_for_kbit_training(model,use_gradient_checkpointing=True,gradient_checkpointing_kwargs={'use_reentrant':False})
    previous=parent
    assert (previous/'complete.ok').is_file(), 'parent adapter not complete'
    model=PeftModel.from_pretrained(model,previous,is_trainable=True)
    model.print_trainable_parameters()
    params=[p for p in model.parameters() if p.requires_grad]
    assert params and all('lora_' in n for n,p in model.named_parameters() if p.requires_grad)
    initial={n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad}
    def loss_for(prompt,choice):
        target=answer(choice)
        full=prompt+target
        ids=torch.tensor([full[:-1]],dtype=torch.long,device='cuda')
        labels=torch.tensor(target,dtype=torch.long,device='cuda')
        logits=model(input_ids=ids,use_cache=False,logits_to_keep=len(target)).logits[0].float()
        assert logits.shape[0]==labels.shape[0],(logits.shape,labels.shape)
        return F.cross_entropy(logits,labels,reduction='sum')
    def evaluate(stage):
        model.eval()
        results=[]
        with torch.no_grad():
            for row,prompt in ev:
                meta=row['meta']; scores={}
                # Exact completion likelihood under permitted options, NOT identical to Ollama grammar sampling.
                for cand in meta['candidates']:
                    scores[cand]=float(-loss_for(prompt,cand))
                picked=max(scores,key=scores.get)
                ids=torch.tensor([prompt],dtype=torch.long,device='cuda')
                output=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),do_sample=False,max_new_tokens=24,eos_token_id=eos,pad_token_id=eos,use_cache=True)
                raw=tok.decode(output[0,len(prompt):],skip_special_tokens=True).strip()
                try:
                    c=decode_candidate(raw,meta['candidates']); valid=True
                except (ValueError,TypeError,KeyError): c=None;valid=False
                result={'source':meta['source'],'family':meta['family'],'options':meta['candidates'],'target':meta['label'],'ranked':picked,'ranked_correct':picked==meta['label'],'generation':raw,'valid':valid,'generated_correct':valid and c==meta['label'],'log_likelihood':scores}
                results.append(result)
                print(stage,meta['source'],'target',meta['label'],'ranked',picked,'generated',raw,flush=True)
        def stats(rows):
            return {'n':len(rows),'ranked_correct':sum(r['ranked_correct'] for r in rows),'valid':sum(r['valid'] for r in rows),'generated_correct':sum(r['generated_correct'] for r in rows)}
        groups=defaultdict(list)
        for row in results:groups[row['family']].append(row)
        return {'cases':results,**stats(results),'multi_action':stats([r for r in results if len(r['options'])>=3]),'by_family':{k:stats(v) for k,v in groups.items()}}
    report={'base_revision':(ROOT/'models/base-revision.txt').read_text().strip(),'data':manifest,'seed':seed,'r':8,'alpha':16,'epochs':args.epochs,'batch_size':1,'gradient_accumulation':args.gradient_accumulation,'learning_rate':args.learning_rate,'parent_adapter':args.parent,'evaluation_limitation':'Dataset composition and provenance must be reviewed, not a demonstrated game win rate. Rank by sequence likelihood, not Ollama grammar. Report multi-action separately.'}
    with model.disable_adapter():
        report['baseline']=evaluate('BASE')
    report['previous_adapter']=evaluate('PARENT')
    (out/'baseline.json').write_text(json.dumps(report,indent=2))
    torch.cuda.empty_cache()
    optimiser=torch.optim.AdamW(params,lr=args.learning_rate,weight_decay=0)
    from transformers import get_cosine_schedule_with_warmup
    total_steps=args.epochs*math.ceil(len(tr)/args.gradient_accumulation)
    scheduler=get_cosine_schedule_with_warmup(optimiser,num_warmup_steps=max(1,total_steps//20),num_training_steps=total_steps)
    model.train()
    torch.cuda.reset_peak_memory_stats()
    steps=0; losses=[]
    for epoch in range(args.epochs):
        random.shuffle(tr)
        for start in range(0,len(tr),args.gradient_accumulation):
            batch=tr[start:start+args.gradient_accumulation]
            optimiser.zero_grad(set_to_none=True)
            group_loss=0.0
            for row,prompt in batch:
                choice=row['meta']['label'];loss=loss_for(prompt,choice)/len(answer(choice))
                if not torch.isfinite(loss):raise RuntimeError('Nonfinite loss')
                group_loss+=float(loss.detach())
                (loss/len(batch)).backward()
            norm=torch.nn.utils.clip_grad_norm_(params,1.0)
            if not torch.isfinite(norm):raise RuntimeError('Nonfinite gradient')
            optimiser.step();scheduler.step();steps+=1
            losses.append(group_loss/len(batch))
            print('TRAIN',epoch+1,f'{steps}/{total_steps}','loss',round(losses[-1],5),'grad',round(float(norm),5),'peak MiB',torch.cuda.max_memory_reserved()//2**20,flush=True)
            if steps%25==0 and steps<total_steps:
                cp=out/'checkpoints'/f'step-{steps:04d}'
                model.save_pretrained(cp,safe_serialization=True)
                (cp/'step.json').write_text(json.dumps({'step':steps,'losses':losses,'parent_adapter':args.parent,'note':'Adapter checkpoint, no optimizer or automatic resume.'},indent=2))
                print('CHECKPOINT',cp,flush=True)
    assert steps>0
    assert any(not torch.equal(p.detach().cpu(),initial[n]) for n,p in model.named_parameters() if p.requires_grad), 'Adapter weights never updated'
    model.save_pretrained(out,safe_serialization=True)
    report.update(steps=steps,losses=losses,peak_vram_mib=torch.cuda.max_memory_reserved()//2**20)
    (out/'training.json').write_text(json.dumps(report,indent=2))
    report['adapted']=evaluate('ADAPTED')
    (out/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print('RESULT', {s:{k:v for k,v in report[s].items() if k not in ('cases','by_family')} for s in ('baseline','previous_adapter','adapted')},flush=True)
    print('Adapter saved:',out,flush=True)
    (out/'complete.ok').touch()
if __name__=='__main__':main()

