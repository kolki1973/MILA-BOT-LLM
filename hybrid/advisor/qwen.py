"""Small native Ollama client: bounded JSON, localhost only, no game control."""
from dataclasses import asdict, dataclass
import http.client
import json
import time
import sqlite3
from urllib.parse import urlsplit
from bridge.protocol import CANDIDATES,Request
from advisor.knowledge import profiles
from advisor.learning import experience_preference

MAX_RESPONSE = 65536

@dataclass(frozen=True)
class Advice:
    candidate: int
    elapsed_ms: float
    status: str
    tokens: int = 0
    learning_matches: int = 0
    decision_source: str = "qwen"

def decode_candidate(raw, candidates):
    if not isinstance(raw,str) or len(raw)>1024:
        raise ValueError("invalid response content")
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result: raise ValueError("duplicate key")
            result[key]=value
        return result
    obj=json.loads(raw,object_pairs_hook=unique)
    if type(obj) is not dict or set(obj)!={"candidate"}:
        raise ValueError("invalid answer schema")
    val=obj["candidate"]
    if type(val) is not int or val not in candidates:
        raise ValueError("candidate not offered")
    return val

class QwenAdvisor:
    def __init__(self,config,connection_factory=http.client.HTTPConnection,experience=None):
        advisor=config["advisor"]
        url=urlsplit(advisor["endpoint"])
        if (url.scheme!="http" or url.hostname not in ("127.0.0.1","localhost","::1")
                or url.username or url.password or url.path not in ("","/")
                or url.query or url.fragment):
            raise ValueError("Ollama endpoint must be loopback HTTP")
        self.host="127.0.0.1" if url.hostname=="localhost" else url.hostname
        self.port=url.port or 11435
        self.model=advisor["model"]
        self.timeout=float(advisor["timeout_seconds"])
        if not 0<self.timeout<=120: raise ValueError("invalid timeout")
        self.keep_alive=advisor.get("keep_alive","2m")
        self.connection_factory=connection_factory
        self.experience=experience

    def choose(self,request:Request)->Advice:
        request.validate()
        started=time.monotonic()
        learning_matches=0
        evidence=[]
        try:
            choices={str(c):CANDIDATES[c] for c in request.candidates}
            observations={"game":"Dungeon Crawl Stone Soup 0.35.0",
                             "turn":request.turn,"hp":request.hp,"max_hp":request.max_hp,
                             "reason":request.reason,"options":choices}
            if request.level is not None:
                observations.update(level=request.level,xl=request.xl,
                                    visible_enemies=request.visible_enemies,danger=request.danger)
            if request.details is not None:
                observations["tactical_details"]=asdict(request.details)
            if request.reason=="petrify":
                observations["threat"]="Visible petrifying monster (basilisk/catoblepas) or impending petrification. Avoid immobilization; prefer early separation or validated defense."
            if request.escape is not None:
                observations["escape_route"]=asdict(request.escape)
                observations["situation"]="Lua stopped during suspected invisible attacker; only checked escape actions are offered. Lower risk is better; 9999 means unavailable."
            if request.context is not None:
                observations["live"]=request.context
                observations["monster_reference"]=profiles(request.context)
                if self.experience is not None:
                    try:
                        measured=self.experience.learned_feedback(request) if hasattr(self.experience,"learned_feedback") else []
                        learning_matches=len(measured)
                        if measured:
                            observations["measured_feedback_not_causal"]=measured
                        else:
                            observations["past_observations_not_causal"]=self.experience.relevant(request)
                        if hasattr(self.experience,"action_evidence"):
                            evidence=self.experience.action_evidence(request)
                            if evidence:observations["matched_action_outcomes_not_causal"]=evidence
                        observations["matching_previous_deaths"]=self.experience.relevant_deaths(request)
                    except (OSError,ValueError,RuntimeError,sqlite3.Error): pass
            if request.reason=="shop":
                observations["situation"]="Safe shop. Choose one affordable offered supply, prioritizing emergency survival and avoiding redundant stock, or 0 to skip. Never suggest unoffered purchases."
            user=json.dumps(observations,separators=(",",":"))
            payload={"model":self.model,"stream":False,"think":False,
                     "keep_alive":self.keep_alive,
                     "format":{"type":"object","properties":{"candidate":{"type":"integer","enum":list(request.candidates)}},
                               "required":["candidate"],"additionalProperties":False},
                     "options":{"temperature":0,"num_ctx":4096,"num_predict":32},
                     "messages":[{"role":"system","content":
                       "You are a cautious tactical ADVISOR, not a game controller. "
                       "Use only the supplied observations, never assume enemies or items are present. "
                       "A weak_gear flag is a heuristic, not proof the alternative weapon is better. "
                       "Consider enchantment, brand and base damage together. Review gear only in safety; "
                       "if rapid HP loss, multiple nearby enemies or repeated retreats, prefer survival. "
                       "Defensive resources listed are observations, not guaranteed usable actions. "
                       "Select exactly one offered candidate integer. Give the best useful recommendation from known information; no_advice is a last resort, not a default. "
                       "When crowd, damage, or petrify means danger, prioritize retreat over holding position unless checked defensive resources offer a materially better option. "
                       "At high HP with a petrifying foe, treat disabling status as urgent even before health drops. "
                       "For an emergency use only offered checked escape actions; prefer a known upstairs or a step toward one unless the alternate is materially safer. "
                       "Some requests are early reviews, before HP drops; do not assume normal tactics are exhausted. Choose 0 only if no offered action is useful. "
                       "Mesmerisation can prohibit walking or controlled blinking away; prefer offered cancellation, teleport or attacking the mesmeriser. Never assume a resource not offered. "
                       "Reach attacks can hit from two squares away, and multiple opponents can overwhelm a healthy early character. Consider checked escape before HP drops, and blink only if offered. "
                       "For active choices, prefer a concrete available resource or a checked move that improves survival; "
                       "fast pursuers and slowing make plain walking dangerous. Evaluate HP, poison, status, distance and equipment. "
                       "Choose targeted disable only if offered. For skills retain Fighting and balance Armour/Dodging by equipment, stop weapon training at mindelay. "
                       "Past observations are examples, not proof of cause; an alternative Lua choice may outperform prior advice. "
                       "Measured feedback describes the actually executed offered candidate, regardless of earlier advice. Later outcomes include intervening actions and luck. Matched action outcome counts are grouped by distinct prior runs, not independent causal experiments. Use similar episodes as weak positive or negative evidence, never as commands; avoid overgeneralizing one death. "
                       "Never issue a command. Return exactly one JSON object with the literal key \"candidate\" and an integer from options, no other keys or explanation. Example format: {\"candidate\":0} (0 is only an example, not the preferred action). Never use choice, decision, action, or a string value as the key or value."},
                       {"role":"user","content":user}]}
            conn=self.connection_factory(self.host,self.port,timeout=self.timeout)
            try:
                conn.request("POST","/api/chat",json.dumps(payload).encode(),
                             {"Content-Type":"application/json"})
                response=conn.getresponse()
                if response.status!=200: raise OSError(f"HTTP {response.status}")
                data=response.read(MAX_RESPONSE+1)
                if len(data)>MAX_RESPONSE: raise ValueError("oversized Ollama response")
            finally:
                conn.close()
            result=json.loads(data)
            if result.get("done") is not True: raise ValueError("incomplete answer")
            value=decode_candidate(result["message"]["content"],request.candidates)
            elapsed=(time.monotonic()-started)*1000
            if elapsed>self.timeout*1000: raise TimeoutError("late response")
            preferred=experience_preference(evidence) if value==0 else None
            if preferred in request.candidates:
                return Advice(preferred,elapsed,"ok",result.get("eval_count",0),learning_matches,"experience")
            return Advice(value,elapsed,"ok",result.get("eval_count",0),learning_matches)
        except (OSError,ValueError,TypeError,KeyError,AttributeError,http.client.HTTPException) as exc:
            # Fallback must be an explicitly offered no-advice. Otherwise no marker.
            return Advice(0 if 0 in request.candidates else -1,
                          (time.monotonic()-started)*1000,type(exc).__name__)
