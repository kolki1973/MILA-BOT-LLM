import collections,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import launcher
from selflearn import prepare,runner,model
from selflearn.dataset import split_of,rule_label,compare

def meta(run,label,kind="comparative"):
    return {"meta":{"run":run,"label":label,"evidence":{"kind":kind}}}
def report(vals, labels):
    results=[dict(source=("generated-v2:" if i<200 else "autolearn:")+str(i),expected=l,actual=l if ok else 0) for i,(ok,l) in enumerate(zip(vals,labels))]
    return dict(n=len(vals),valid=len(vals),correct=sum(vals),multi_correct=sum(vals),median_s=.5,max_s=2,results=results)
class SelfLearnTests(unittest.TestCase):
    def test_quality_gate_improvement_and_regression(self):
        labels=[1]*200+[1,18]*6
        old=report([True]*200+[True]*6+[False]*6,labels)
        new=report([True]*200+[True]*12,labels)
        self.assertFalse(runner.quality(old,new,200,20))
        self.assertTrue(runner.quality(old,old,200,20))
        worse=report([False]+[True]*199+[True]*12,labels)
        self.assertTrue(runner.quality(old,worse,200,20))
        new["max_s"]=22
        self.assertTrue(runner.quality(old,new,200,20))
    def test_no_training_on_one_action_or_weak_rule_only(self):
        train=[meta(str(i),1) for i in range(100)]
        ev=[meta(str(i),1 if i%2 else 18) for i in range(12)]
        self.assertTrue(prepare.eligibility(train,ev)[0])
        train=[meta(str(i),1 if i%2 else 18,"rule_supported_observation") for i in range(100)]
        self.assertTrue(prepare.eligibility(train,ev)[0])
        for r in train[:8]:r["meta"]["evidence"]["kind"]="comparative"
        self.assertFalse(prepare.eligibility(train,ev)[0])
    def test_run_split_is_stable(self):
        ids=[f"{n:016x}" for n in range(100)]
        a=[split_of(r) for r in ids]
        self.assertEqual(a,[split_of(r) for r in ids])
        self.assertIn("train",a);self.assertIn("eval",a)
    def test_model_fallback_on_corrupt_pointer(self):
        with tempfile.TemporaryDirectory() as d,patch.object(model,"STATE",Path(d)):
            (Path(d)/"active.json").write_text('{"job":"../../invalid"}')
            self.assertEqual(model.active()[:2],(model.V3,model.V3_ADAPTER))
    def test_handoff_only_at_death(self):
        args=SimpleNamespace(paused=False,permanent=True,self_learn_handoff=True)
        dead=dict(code=0,has_save=False,saved=None,error=False,death=True)
        with tempfile.TemporaryDirectory() as d,patch.object(prepare,"STATE",Path(d)),patch.object(prepare,"inspect",return_value=({"eligible":True},None,None,None)),patch.object(launcher,"run_game",return_value=dead),patch.object(launcher,"STOP",False):
            self.assertEqual(launcher.play_session(args,{},Path(d),Path(d),True,lockfd=123),75)
        with tempfile.TemporaryDirectory() as d,patch.object(prepare,"inspect") as audit,patch.object(launcher,"run_game",return_value=dict(dead,has_save=True)),patch.object(launcher,"STOP",False):
            self.assertEqual(launcher.play_session(args,{},Path(d),Path(d),True,lockfd=123),0)
            audit.assert_not_called()
    def test_no_gpu_or_training_when_data_insufficient(self):
        with patch.object(runner,"inspect",return_value=({"eligible":False},None,None,None)),patch.object(runner,"status"),patch.object(runner,"preflight") as pre:
            self.assertFalse(runner.run());pre.assert_not_called()
if __name__=="__main__":unittest.main()
