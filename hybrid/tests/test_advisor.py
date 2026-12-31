import json,tempfile,time,unittest
from pathlib import Path
from advisor.qwen import QwenAdvisor,decode_candidate,Advice
from advisor.worker import AdvisorWorker
from advisor.config import load_config
from bridge.protocol import Request,Publisher

RUN="1234567812345678"
REQ=Request(RUN,1,42,10,20,"tactic",(0,1,2))
class FakeResponse:
    status=200
    def read(self,n):return json.dumps({"done":True,"message":{"content":'{"candidate":1}'},"eval_count":7}).encode()
class FakeConnection:
    def __init__(self,*args,**kwargs):pass
    def request(self,method,path,body,headers):
        data=json.loads(body)
        assert path=="/api/chat" and data["think"] is False
        assert 'literal key "candidate"' in data["messages"][0]["content"]
        assert data["format"]["required"]==["candidate"]
        assert data["format"]["additionalProperties"] is False
        assert data["format"]["properties"]["candidate"]["enum"]==list(map(int,json.loads(data["messages"][1]["content"])["options"]))
    def getresponse(self):return FakeResponse()
    def close(self):pass
class Dummy:
    def choose(self,req):
        time.sleep(0.02)
        return Advice(1,20,"ok")

class AdvisorTests(unittest.TestCase):
    def test_strict_json(self):
        self.assertEqual(decode_candidate('{"candidate":2}',REQ.candidates),2)
        for raw in ('{"candidate":true}','{"candidate":4}','{"candidate":1,"candidate":2}',
                    '{"candidate":1,"command":"x"}','text','{"candidate":"1"}',
                    '{"choice":1}','{"decision":1}','{"action":1}'):
            with self.subTest(raw=raw),self.assertRaises(ValueError):decode_candidate(raw,REQ.candidates)
    def test_native_client(self):
        result=QwenAdvisor(load_config(),FakeConnection).choose(REQ)
        self.assertEqual((result.candidate,result.status),(1,"ok"))
    def test_remote_endpoint_rejected(self):
        conf=load_config();conf["advisor"]["endpoint"]="http://example.org:11435"
        with self.assertRaises(ValueError):QwenAdvisor(conf,FakeConnection)
    def test_worker_busy_and_publish(self):
        with tempfile.TemporaryDirectory() as root:
            pub=Publisher(Path(root),RUN);worker=AdvisorWorker(Dummy(),pub)
            try:
                self.assertEqual(worker.submit(REQ),"submitted")
                self.assertEqual(worker.submit(Request(RUN,2,43,10,20,"tactic",(0,1))),"busy")
                self.assertIsNone(worker.poll(42))
                time.sleep(0.06)
                self.assertEqual(worker.poll(42)[2],"published")
                self.assertTrue((pub.directory/"reply_1_42_1.lua").exists())
            finally:worker.close()
    def test_worker_stale_and_expiry(self):
        for turn,deadline,expected in [(43,1,"stale"),(42,0.001,"expired")]:
            with tempfile.TemporaryDirectory() as root:
                pub=Publisher(Path(root),RUN);worker=AdvisorWorker(Dummy(),pub,deadline=deadline)
                try:
                    worker.submit(REQ);time.sleep(0.06)
                    self.assertEqual(worker.poll(turn)[2],expected)
                    self.assertFalse(any(pub.directory.iterdir()))
                finally:worker.close()

class ContextTests(unittest.TestCase):
    def test_context_frame(self):
        from bridge.protocol import parse_request
        r=parse_request(f"MILA_BRIDGE/2 REQUEST {RUN} 1 43 12 19 tactic 0,1 D:3 4 2 1")
        self.assertEqual((r.level,r.xl,r.visible_enemies,r.danger),("D:3",4,2,True))
        with self.assertRaises(ValueError):
            parse_request(f"MILA_BRIDGE/2 REQUEST {RUN} 1 43 12 19 tactic 0,1 D:3 99 2 1")

class OfflineConnection:
    def __init__(self,*args,**kwargs):pass
    def request(self,*args,**kwargs):raise ConnectionRefusedError()
    def close(self):pass

class AdvisorFailureTests(unittest.TestCase):
    def test_offline_fallback(self):
        advice=QwenAdvisor(load_config(),OfflineConnection).choose(REQ)
        self.assertEqual(advice.candidate,0)
        self.assertEqual(advice.status,"ConnectionRefusedError")
    def test_shutdown_does_not_publish(self):
        with tempfile.TemporaryDirectory() as root:
            pub=Publisher(Path(root),RUN)
            worker=AdvisorWorker(Dummy(),pub)
            worker.submit(REQ)
            worker.close()
            self.assertIsNone(worker.poll(42))
            self.assertFalse(any(pub.directory.iterdir()))

    def test_petrifier_bypasses_ordinary_cooldown(self):
        with tempfile.TemporaryDirectory() as root:
            pub=Publisher(Path(root),RUN);worker=AdvisorWorker(Dummy(),pub)
            try:
                worker.submit(REQ);time.sleep(0.06)
                self.assertEqual(worker.poll(42)[2],"published")
                self.assertEqual(worker.submit(Request(RUN,2,43,10,20,"petrify",(1,))),"submitted")
                time.sleep(0.06)
                self.assertEqual(worker.poll(43)[2],"published")
                self.assertTrue((pub.directory/"reply_2_43_1.lua").exists())
            finally:worker.close()
