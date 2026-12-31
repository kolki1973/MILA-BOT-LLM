import json,tempfile,unittest,subprocess
from dataclasses import asdict,replace
from pathlib import Path
from advisor.config import load_config,ROOT
from advisor.memory import ExperienceStore
from advisor.qwen import QwenAdvisor
from bridge.protocol import Request,parse_request
from test_advisor import FakeConnection

def request(run="1234567812345678",seq=1,turn=42,choices=(0,1,18)):
    return Request(run,seq,turn,20,30,"critical",choices,
                   level="D:4",xl=5,visible_enemies=1,danger=True,
                   context={"enemies":[{"name":"orc priest","x":1,"y":0}],"poisoned":False})
class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store=ExperienceStore(Path(self.temp.name)/"learning.db")
    def record(self,r,candidate=1,source="lua",result="queued"):
        self.store.record("request",r.run,asdict(r))
        self.store.record("reply",r.run,dict(seq=r.seq,recommendation="priority_ranged_shot",status="published"))
        self.store.record("action",r.run,dict(seq=r.seq,turn=r.turn,plan="move",actual_candidate=candidate,action_source=source,action_status=result))
    def obs(self,r,phase,delta,hp=20,danger=False):
        self.store.record("observation",r.run,dict(seq=r.seq,turn=r.turn+delta,hp=hp,max_hp=30,level=r.level,visible=int(danger),danger=danger,phase=phase))
    def test_outcome_persistence_and_actual_not_advice(self):
        r=request();self.record(r)
        self.obs(r,"next",1)
        self.assertEqual(self.store.learning_stats()["measured"],0)
        self.obs(r,"later",8)
        reopened=ExperienceStore(self.store.path)
        self.assertEqual(reopened.learning_stats()["safer"],1)
        examples=reopened.learned_feedback(r)
        self.assertEqual(examples[0]["actual_candidate"],1)
        self.assertEqual(examples[0]["source"],"lua")
        self.assertEqual(examples[0]["outcome"],"safer")
        self.assertEqual(reopened.learned_feedback(replace(r,candidates=(0,18))),[])
        self.assertEqual(reopened.learned_feedback(replace(r,context={"enemies":[{"name":"hydra"}]})),[])
        seen=[]
        class Conn(FakeConnection):
            def request(self,method,path,body,headers):
                super().request(method,path,body,headers);seen.append(json.loads(body))
        QwenAdvisor(load_config(),Conn,experience=reopened).choose(r)
        obs=json.loads(seen[0]["messages"][1]["content"])
        self.assertEqual(obs["measured_feedback_not_causal"][0]["actual_candidate"],1)
    def test_blink_and_mesmerisation_feedback(self):
        r=replace(request(),candidates=(0,10,18),context={"enemies":[{"name":"Maggie"}],"blinking":True})
        self.record(r,candidate=10,source="qwen")
        self.obs(r,"next",1)
        self.obs(r,"later",8)
        self.assertEqual(self.store.learned_feedback(r)[0]["actual_candidate"],10)
        blocked=replace(r,context={"enemies":[{"name":"Maggie"}],"mesmerised":True})
        self.assertEqual(self.store.learned_feedback(blocked),[])
        anchored=replace(r,context={"enemies":[{"name":"Maggie"}],"anchored":True})
        self.assertEqual(self.store.learned_feedback(anchored),[])
    def test_checked_wand_feedback(self):
        r=replace(request(),candidates=(0,16,35,36,37,38,39,40,41),
                  context={"enemies":[{"name":"hornet","wand_options":[16,35,36]}],"stalled_shots":3})
        self.assertIs(r.validate(),r)
        self.record(r,candidate=36)
        self.obs(r,"next",1)
        self.obs(r,"later",8)
        self.assertEqual(self.store.learned_feedback(r)[0]["actual_candidate"],36)
    def test_bad_evidence_ignored(self):
        for i,candidate,result,delta in [(1,1,"rejected",1),(2,12,"queued",1),(3,1,"queued",0),(4,1,"queued",5)]:
            r=request(seq=i);self.record(r,candidate,result=result)
            self.obs(r,"next",delta);self.obs(r,"later",8)
        self.assertEqual(self.store.learning_stats()["measured"],0)
    def test_negative_and_save_not_death(self):
        r=request();self.record(r);self.obs(r,"next",1,15,True)
        self.store.record("outcome",r.run,dict(turn=44,outcome="saved"))
        self.assertEqual(self.store.learning_stats()["measured"],0)
        self.store.record("outcome",r.run,dict(turn=44,outcome="death"))
        self.assertEqual(self.store.learning_stats()["worse"],1)
        self.assertTrue(self.store.learned_feedback(r)[0]["death_nearby"])
    def test_exact_terminal_without_next_observation(self):
        r=request();self.record(r)
        self.store.record("outcome",r.run,dict(turn=r.turn,outcome="death"))
        self.assertEqual(self.store.learning_stats()["worse"],1)
        case=self.store.learned_feedback(r)[0]
        self.assertTrue(case["terminal_without_followup"])
        self.assertIsNone(case["hp_after"])
        self.assertIsNone(case["visible_after"])
        self.assertEqual(case["turns"],0)

    def test_unobserved_terminal_not_same_turn_is_not_evidence(self):
        r=request();self.record(r)
        self.store.record("outcome",r.run,dict(turn=r.turn+2,outcome="death"))
        self.assertEqual(self.store.learning_stats()["measured"],0)

    def test_read_only_progress_report(self):
        from selflearn.report import report
        r=request();self.record(r)
        self.store.record("outcome",r.run,dict(turn=r.turn,outcome="death"))
        with self.store.connect() as c:
            c.execute("INSERT INTO deaths VALUES (?,?,?,?)",("id","D:4","ogre",json.dumps({"place":"D:4","turn":"135","killer":"ogre"})))
        data=report(self.store.path)
        self.assertEqual(data["measured"],1)
        self.assertEqual(data["immediate_terminal_observations"],1)
        self.assertEqual(data["recent_20_deaths"]["median_dungeon_death_depth"],4)
        self.assertEqual(data["previous_20_deaths"]["deaths"],0)
        self.assertEqual(data["actions"]["retreat"]["worse"],1)

    def test_overlapping_episodes(self):
        for i in range(1,5):
            r=request(seq=i,turn=42+i);self.record(r);self.obs(r,"next",1);self.obs(r,"later",8)
        self.assertEqual(self.store.learning_stats()["measured"],4)
        self.assertEqual(len(self.store.learned_feedback(request())),1)
    def test_health_loss(self):
        r=request();self.record(r);self.obs(r,"next",1,18,True);self.obs(r,"later",8,10,True)
        self.assertEqual(self.store.learning_stats()["worse"],1)

    def test_lua_telemetry_only_does_not_wait(self):
        code="""local c=assert(loadfile(arg[1]))().new("1234567812345678",80)
crawl={stderr=print}
local s={level="D:4",xl=5,enemies=1,danger=true,context={enemies={{name="orc priest"}}}}
assert(c:request_v5(42,20,30,"critical",{0,18,35,36,41},s,true)==1)
assert(c.pending==nil)
assert(c:request_v5(43,19,30,"critical",{0,1,18},s)==2)
assert(c.pending.seq==2)
"""
        script=Path(self.temp.name)/"wire.lua";script.write_text(code)
        lines=subprocess.check_output(["luajit",str(script),str(ROOT/"bridge/client.lua")],text=True).splitlines()
        self.assertTrue(lines[0].startswith("MILA_LEARN/5 REQUEST "))
        r=parse_request(lines[0].replace("MILA_LEARN/5","MILA_BRIDGE/5",1))
        self.assertEqual(r.candidates,(0,18,35,36,41))
        self.assertEqual(parse_request(lines[1]).seq,2)
    def test_audit_replay_is_idempotent(self):
        r=request()
        logs=Path(self.temp.name)/"logs";logs.mkdir()
        entries=[dict(event="request",**asdict(r)),dict(event="action",seq=1,turn=42,plan="move",actual_candidate=1,action_source="lua",action_status="queued"),dict(event="observation",seq=1,turn=43,hp=20,max_hp=30,level="D:4",visible=1,danger=True,phase="next"),dict(event="observation",seq=1,turn=50,hp=20,max_hp=30,level="D:4",visible=0,danger=False,phase="later")]
        (logs/"advice-test.jsonl").write_text("".join(json.dumps(dict(e,run=r.run))+"\n" for e in entries))
        self.assertEqual(self.store.import_audits(logs),4)
        self.assertEqual(self.store.import_audits(logs),0)
        self.assertEqual(self.store.learning_stats()["safer"],1)

    def test_multi_run_action_evidence_and_no_advice_fallback(self):
        from advisor.learning import experience_preference
        for n in range(1,7):
            r=request(run=f"{n:016x}")
            candidate=1 if n<=3 else 18
            self.record(r,candidate)
            self.obs(r,"next",1)
            self.obs(r,"later",8,20 if n<=3 else 8,n>3)
        r=request()
        evidence=self.store.action_evidence(r)
        self.assertEqual(experience_preference(evidence),1)
        self.assertIsNone(experience_preference(self.store.action_evidence(replace(r,candidates=(0,1)))))
        self.assertEqual(self.store.action_evidence(replace(r,context={"enemies":[{"name":"hydra"}]})),[])
        class NoAdviceResponse:
            status=200
            def read(self,n):return b'{"done":true,"message":{"content":"{\\"candidate\\":0}"}}'
        class NoAdviceConnection(FakeConnection):
            def getresponse(self):return NoAdviceResponse()
        result=QwenAdvisor(load_config(),NoAdviceConnection,experience=self.store).choose(r)
        self.assertEqual((result.candidate,result.decision_source),(1,"experience"))
        explicit=QwenAdvisor(load_config(),FakeConnection,experience=self.store).choose(r)
        self.assertEqual(explicit.decision_source,"qwen")
    def test_preparation_and_new_candidates(self):
        r=replace(request(),candidates=(0,42,43,44,45,46))
        self.assertIs(r.validate(),r)
        self.store.record("preparation",r.run,dict(turn=42,kind="discover_potion",result="queued",before=0,after=1))
        self.store.record("preparation",r.run,dict(turn=42,kind="discover_potion",result="queued",before=0,after=1))
        stats=self.store.learning_stats()
        self.assertEqual((stats["preparation"],stats["preparation_gains"],stats["measured"]),(1,1,0))
