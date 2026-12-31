"""Strict wire format and atomic data-only reply markers."""
from dataclasses import dataclass
from pathlib import Path
import os
import json
import math
import re
import stat
import tempfile

PREFIX = "MILA_BRIDGE/1 REQUEST "
PREFIXES = (PREFIX, "MILA_BRIDGE/2 REQUEST ", "MILA_BRIDGE/3 REQUEST ", "MILA_BRIDGE/4 REQUEST ", "MILA_BRIDGE/5 REQUEST ")
RUN_RE = re.compile(r"[a-f0-9]{16}")
REASONS = frozenset({"probe", "stuck", "gear", "tactic", "damage", "crowd", "arrival", "retreat", "emergency", "petrify", "critical", "skills", "shop"})
CANDIDATES = {0: "no_advice", 1: "retreat", 2: "rest", 3: "explore", 4: "evaluate_gear", 5: "review_defensive_resources", 6: "hold_and_fight", 7: "ascend_known_stair", 8: "step_toward_known_upstairs", 9: "checked_disengagement_step"}
CANDIDATES.update({10:"blink_to_checked_safety",11:"start_teleport",12:"drink_heal_wounds",13:"drink_curing",14:"drink_haste",15:"drink_cancellation",16:"zap_light_checked_target",17:"zap_paralysis_checked_target",18:"priority_ranged_shot",19:"activate_heroism",20:"activate_finesse",27:"zap_iceblast_checked_group",21:"balanced_ranged_and_defense",22:"ranged_and_fighting",23:"armour_and_fighting",24:"dodging_and_fighting",25:"fighting_and_defense",26:"evocations_and_fighting"})
CANDIDATES.update({35:"zap_acid_checked_target",36:"zap_roots_checked_target",37:"zap_charming_checked_target",38:"zap_mindburst_checked_target",39:"zap_warping_checked_target",40:"zap_flame_checked_target",41:"zap_quicksilver_checked_target"})
CANDIDATES.update({42:'read_fear_checked_susceptible',43:'read_butterflies_escape',44:'read_fog_break_ranged_los',45:'reposition_clear_blocked_shot',46:'last_chance_unknown_potion'})
TACTICAL_IDS={0,1,4,5,10,11,12,13,14,15,16,17,18,19,20,27,35,36,37,38,39,40,41,42,43,44,45,46}
SKILL_IDS={0,21,22,23,24,25,26}
CANDIDATES.update({28:'buy_blink',29:'buy_teleport',30:'buy_heal_wounds',31:'buy_curing',32:'buy_fear',33:'buy_identify',34:'buy_enchant_weapon'})
SHOP_IDS={0,28,29,30,31,32,33,34}
def validate_context(value, depth=0):
    if depth>5: raise ValueError("context nesting")
    if type(value) is dict:
        if len(value)>40 or any(type(k) is not str or not re.fullmatch(r"[a-zA-Z0-9_ -]{1,48}",k) for k in value): raise ValueError("context keys")
        for v in value.values(): validate_context(v,depth+1)
    elif type(value) is list:
        if len(value)>24: raise ValueError("context list")
        for v in value: validate_context(v,depth+1)
    elif type(value) is str:
        if len(value)>160 or any(ord(c)<32 for c in value): raise ValueError("context string")
    elif type(value) in (float,int):
        if not math.isfinite(value) or abs(value)>MAX_INT: raise ValueError("context number")
    elif value is not None and type(value) is not bool: raise ValueError("context value")
MAX_INT = 2_147_483_647
WIRE_RE = re.compile(r"MILA_BRIDGE/1 REQUEST ([a-f0-9]{16}) ([0-9]{1,10}) ([0-9]{1,10}) ([0-9]{1,5}) ([0-9]{1,5}) ([a-z]{1,12}) ([0-6](?:,[0-6]){0,4})")
WIRE2_RE = re.compile(WIRE_RE.pattern.replace("BRIDGE/1","BRIDGE/2") + r" ([A-Za-z][A-Za-z0-9_]{0,15}(?::[0-9]{1,2})?) ([0-9]{1,2}) ([0-9]{1,3}) ([01])")
TOKEN = r"[a-z0-9_]{1,24}"
PLUS = r"(?:na|-?[0-9]{1,2})"
WIRE3_RE = re.compile(WIRE2_RE.pattern.replace("BRIDGE/2","BRIDGE/3") +
    rf" ({TOKEN}) ({TOKEN}) ({PLUS}) ([0-9]{{1,2}}) ({TOKEN}) ({TOKEN}) ({PLUS}) ([0-9]{{1,2}})"
    r" ([0-9]{1,3}) ([0-9]{1,3}) ([0-9]{1,5}) ([0-9]{1,2}) ([01])"
    r" ([0-9]{1,3}) ([0-9]{1,3}) ([0-9]{1,3}) ([0-9]{1,3}) ([01]) ([01])")
DIRECTION = r"(?:n|ne|e|se|s|sw|w|nw|none)"
WIRE4_RE = re.compile(WIRE2_RE.pattern.replace("BRIDGE/2","BRIDGE/4").replace("[0-6]","[0-9]") +
    rf" ([01]) ({DIRECTION}) ([0-9]{{1,4}}) ([0-9]{{1,4}}) ({DIRECTION}) ([0-9]{{1,4}})")
LEVEL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,15}(?::[0-9]{1,2})?")
PAYLOAD = b"return true\n"

@dataclass(frozen=True)
class TacticalDetails:
    weapon: str
    brand: str
    plus: int | None
    base_damage: int
    alternative: str
    alternative_brand: str
    alternative_plus: int | None
    alternative_base_damage: int
    near: int
    ranged: int
    recent_hp_loss: int
    retreats: int
    weak_gear: bool
    heal_wounds: int
    blinking: int
    teleportation: int
    iceblast_charges: int
    heroism_available: bool
    finesse_available: bool

    def validate(self, enemies, maximum):
        for value in (self.weapon,self.brand,self.alternative,self.alternative_brand):
            if not isinstance(value,str) or not re.fullmatch(TOKEN,value):
                raise ValueError("invalid gear token")
        for value in (self.plus,self.alternative_plus):
            if value is not None and (type(value) is not int or not -99<=value<=99):
                raise ValueError("invalid enchantment")
        for value,limit in ((self.base_damage,99),(self.alternative_base_damage,99),
                (self.near,enemies),(self.ranged,enemies),(self.recent_hp_loss,maximum),
                (self.retreats,99),(self.heal_wounds,999),(self.blinking,999),
                (self.teleportation,999),(self.iceblast_charges,999)):
            if type(value) is not int or not 0<=value<=limit:
                raise ValueError("invalid detail number")
        if any(type(v) is not bool for v in (self.weak_gear,self.heroism_available,self.finesse_available)):
            raise ValueError("invalid detail flag")
        return self

@dataclass(frozen=True)
class EscapeDetails:
    stair_here: bool
    route_direction: str
    route_distance: int
    route_risk: int
    alternate_direction: str
    alternate_risk: int

    def validate(self, candidates):
        if type(self.stair_here) is not bool:
            raise ValueError("invalid stair flag")
        for direction in (self.route_direction,self.alternate_direction):
            if not isinstance(direction,str) or not re.fullmatch(DIRECTION,direction):
                raise ValueError("invalid escape direction")
        for value in (self.route_distance,self.route_risk,self.alternate_risk):
            if type(value) is not int or not 0<=value<=9999:
                raise ValueError("invalid escape number")
        expected={0}
        if self.stair_here: expected.add(7)
        if self.route_direction!="none": expected.add(8)
        if self.alternate_direction!="none": expected.add(9)
        if (set(candidates)!=expected or
                self.route_direction!="none" and self.route_direction==self.alternate_direction):
            raise ValueError("escape offers do not match checked actions")
        return self

@dataclass(frozen=True)
class Request:
    run: str
    seq: int
    turn: int
    hp: int
    max_hp: int
    reason: str
    candidates: tuple[int, ...]
    level: str | None = None
    xl: int | None = None
    visible_enemies: int | None = None
    danger: bool | None = None
    details: TacticalDetails | None = None
    escape: EscapeDetails | None = None
    context: dict | None = None

    def validate(self):
        if not isinstance(self.run,str) or not RUN_RE.fullmatch(self.run):
            raise ValueError("invalid run")
        if type(self.seq) is not int or not 1 <= self.seq <= MAX_INT:
            raise ValueError("invalid sequence")
        if type(self.turn) is not int or not 0 <= self.turn <= MAX_INT:
            raise ValueError("invalid turn")
        if type(self.hp) is not int or type(self.max_hp) is not int or not 0 < self.hp <= self.max_hp <= 99999:
            raise ValueError("invalid hp")
        if self.reason not in REASONS:
            raise ValueError("invalid reason")
        if not 1 <= len(self.candidates) <= (16 if self.context is not None else 5) or any(type(c) is not int or c not in CANDIDATES for c in self.candidates) or len(set(self.candidates)) != len(self.candidates):
            raise ValueError("invalid candidates")
        if self.context is not None:
            allowed=SHOP_IDS if self.reason=="shop" else SKILL_IDS if self.reason=="skills" else TACTICAL_IDS
            if (self.reason=="emergency" or self.level is None or self.escape is not None
                    or type(self.context) is not dict or not set(self.candidates)<=allowed or 0 not in self.candidates):
                raise ValueError("invalid active context")
            validate_context(self.context)
            if self.reason=="shop":
                gold=self.context.get("gold")
                entries=self.context.get("shop_items")
                if self.danger is not False or self.visible_enemies!=0 or type(gold) is not int or gold<0 or type(entries) is not list:
                    raise ValueError("unsafe shop context")
                if any(type(e) is not dict or type(e.get("price")) is not int or not 0<e["price"]<=gold or type(e.get("candidate")) is not int or not isinstance(e.get("name"),str) for e in entries):
                    raise ValueError("invalid shop stock")
                if len(entries)!=len(self.candidates)-1 or {e["candidate"] for e in entries}!=set(self.candidates)-{0}:
                    raise ValueError("shop candidate mismatch")
        elif self.reason in ("critical","skills","shop"):
            raise ValueError("active request requires context")
        elif self.reason=="emergency":
            if self.level is None or self.danger is not True or not isinstance(self.escape,EscapeDetails):
                raise ValueError("emergency requires checked escape context")
            self.escape.validate(self.candidates)
        elif self.escape is not None or any(c>6 for c in self.candidates):
            raise ValueError("escape actions only permitted in emergency")
        state=(self.level,self.xl,self.visible_enemies,self.danger)
        if any(v is not None for v in state):
            if (not isinstance(self.level,str) or not LEVEL_RE.fullmatch(self.level)
                    or type(self.xl) is not int or not 1<=self.xl<=27
                    or type(self.visible_enemies) is not int or not 0<=self.visible_enemies<=999
                    or type(self.danger) is not bool):
                raise ValueError("invalid tactical context")
        if self.details is not None:
            if self.level is None or not isinstance(self.details,TacticalDetails):
                raise ValueError("details require tactical context")
            self.details.validate(self.visible_enemies,self.max_hp)
        return self

def parse_request(line: str) -> Request:
    if line.startswith(PREFIXES[4]):
        if len(line)>18000: raise ValueError("oversized v5 request")
        try:
            def unique(pairs):
                result={}
                for k,v in pairs:
                    if k in result: raise ValueError("duplicate key")
                    result[k]=v
                return result
            obj=json.loads(line[len(PREFIXES[4]):],object_pairs_hook=unique)
            if set(obj)!={"run","seq","turn","hp","max_hp","reason","candidates","level","xl","visible_enemies","danger","context"}: raise ValueError("invalid v5 fields")
            obj["candidates"]=tuple(obj["candidates"])
            return Request(**obj).validate()
        except (TypeError,KeyError,AttributeError,RecursionError,OverflowError) as exc: raise ValueError("invalid v5 request") from exc
    v3=line.startswith(PREFIXES[2])
    v4=line.startswith(PREFIXES[3])
    if len(line) > (320 if v3 or v4 else 160):
        raise ValueError("oversized request")
    pattern=WIRE4_RE if v4 else WIRE3_RE if v3 else WIRE_RE if line.startswith(PREFIX) else WIRE2_RE
    match = pattern.fullmatch(line.rstrip("\r\n"))
    if not match:
        raise ValueError("invalid request")
    run, seq, turn, hp, maximum, reason, candidates, *state = match.groups()
    context = (state[0],int(state[1]),int(state[2]),state[3]=="1") if state else ()
    if v3:
        d=state[4:]
        plus=lambda value: None if value=="na" else int(value)
        details=TacticalDetails(d[0],d[1],plus(d[2]),int(d[3]),d[4],d[5],plus(d[6]),int(d[7]),
            int(d[8]),int(d[9]),int(d[10]),int(d[11]),d[12]=="1",
            int(d[13]),int(d[14]),int(d[15]),int(d[16]),d[17]=="1",d[18]=="1")
        context=(*context,details)
    if v4:
        e=state[4:]
        context=(*context,None,EscapeDetails(e[0]=="1",e[1],int(e[2]),int(e[3]),e[4],int(e[5])))
    return Request(run,int(seq),int(turn),int(hp),int(maximum),reason,
                   tuple(map(int,candidates.split(","))),*context).validate()

def marker_name(request: Request, candidate: int) -> str:
    request.validate()
    if type(candidate) is not int or candidate not in request.candidates:
        raise ValueError("candidate was not offered")
    return f"reply_{request.seq}_{request.turn}_{candidate}.lua"

class Publisher:
    """One trusted writer for a private per-process mailbox."""
    def __init__(self, game_dir: Path, run: str):
        if not RUN_RE.fullmatch(run):
            raise ValueError("invalid run")
        self.run = run
        self.directory = Path(game_dir) / ("mila_bridge_" + run)
        self.directory.mkdir(mode=0o700, exist_ok=False)
        self.directory.chmod(0o700)
        self._published = set()

    def publish(self, request: Request, candidate: int) -> Path:
        name = marker_name(request,candidate)
        if request.run != self.run:
            raise ValueError("wrong run")
        if request.seq in self._published:
            raise ValueError("sequence already answered")
        st = self.directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
            raise ValueError("mailbox is not private")
        target = self.directory / name
        fd,tmp = tempfile.mkstemp(prefix=".reply-",dir=self.directory)
        try:
            with os.fdopen(fd,"wb") as handle:
                handle.write(PAYLOAD)
            os.replace(tmp,target)
            self._published.add(request.seq)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return target
