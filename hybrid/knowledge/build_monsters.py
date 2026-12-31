"""Generate factual DCSS 0.35 monster index from the local tagged source."""
import json,re,hashlib,sys
from pathlib import Path
src=Path(sys.argv[1])
raw=(src/"mon-data.h").read_text()
spell=(src/"mon-spell.h").read_text()
books={}
for m in re.finditer(r'\{\s*(MST_\w+)\s*,\s*\{(.*?)\}\s*\}',spell,re.S):
    books[m[1]]=sorted(set(re.findall(r'SPELL_\w+',m[2])))
rows={}
for m in re.finditer(r'(?ms)^\{\s*\n\s*(MONS_[A-Z0-9_]+),[^\n]*?"([^"\n]+)"\s*,\s*\n(.*?)^\},',raw):
    ident,name,body=m.groups()
    body=re.sub(r'/\*.*?\*/|//[^\n]*','',body,flags=re.S)
    parts=[]; start=depth=0
    for i,c in enumerate(body):
        if c in '{(': depth+=1
        elif c in '})': depth-=1
        elif c==',' and depth==0:
            parts.append(body[start:i].strip());start=i+1
    if len(parts)<22:continue
    try: speed=int(parts[18]); hd=int(parts[9]); ac=int(parts[11]); ev=int(parts[12])
    except ValueError: continue
    flags=re.findall(r'\bM_[A-Z0-9_]+',parts[0])
    attacks=sorted(set(re.findall(r'AF_\w+',parts[8])))
    book=parts[13]; spells=[x for x in books.get(book,[]) if x not in ("SPELL_WIZARD","SPELL_MAGICAL")]
    tags=[]
    if speed>10:tags.append("fast_pursuer")
    if "M_INVIS" in flags:tags.append("invisible")
    for tag,pattern in (("poison","POISON|VENOM"),("slow","SLOW"),("paralysis","PARALY"),("petrification","PETRIF"),("summoning","SUMMON|CALL_"),("fire","FIRE|FLAME|STICKY"),("cold","COLD|ICE|FREEZ"),("electricity","ELEC|LIGHTNING"),("torment","TORMENT"),("corrosion","CORROS|ACID"),("confusion","CONFUS"),("teleport","BLINK|TELEPORT"),("silence","SILENCE"),("draining","DRAIN"),("banishment","BANISH")):
        if re.search(pattern," ".join(attacks+spells)):tags.append(tag)
    row=dict(id=ident,name=name,speed=speed,hd=hd,ac=ac,ev=ev,flags=flags,attack_flavours=attacks,resistances=parts[1],spellbook=book,spells=spells,risk_tags=tags,base_attacks=[dict(type=t,flavour=f,damage=int(d)) for t,f,d in re.findall(r"(AT_\w+)\s*,\s*(AF_\w+)\s*,\s*(\d+)",parts[8])],willpower=parts[7])
    rows.setdefault(name.casefold(),[]).append(row)
out=dict(version="0.35.0",source_sha256=hashlib.sha256(raw.encode()).hexdigest(),spell_sha256=hashlib.sha256(spell.encode()).hexdigest(),entries=sum(map(len,rows.values())),monsters=rows)
assert out["entries"]>600 and rows["unseen horror"][0]["speed"]==30 and rows["sixfirhy"][0]["speed"]==40, (out["entries"],rows.get("unseen horror"),rows.get("sixfirhy"))
Path(__file__).with_name("monsters-0.35.json").write_text(json.dumps(out,ensure_ascii=False,separators=(",",":"))+"\n")
print(out["entries"],"entries,",len(rows),"names,",len(books),"spellbooks")

