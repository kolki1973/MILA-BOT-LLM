import os
import tempfile
import unittest
from pathlib import Path
from bridge.protocol import parse_request, Publisher, marker_name, PAYLOAD

RUN = "1234abcd5678ef90"
REQ = f"MILA_BRIDGE/1 REQUEST {RUN} 1 43 12 19 tactic 0,1,2"

class BridgeProtocolTests(unittest.TestCase):
    def test_roundtrip(self):
        req = parse_request(REQ)
        self.assertEqual((req.turn,req.hp,req.max_hp,req.candidates),(43,12,19,(0,1,2)))
        with tempfile.TemporaryDirectory() as root:
            publisher = Publisher(Path(root),RUN)
            marker = publisher.publish(req,1)
            self.assertEqual(marker.name,"reply_1_43_1.lua")
            self.assertEqual(marker.read_bytes(),PAYLOAD)
            self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ValueError):
                publisher.publish(req,2)
    def test_reject_bad_frames(self):
        for frame in (REQ+" extra",REQ.replace("0,1,2","0,1,1"),
                      REQ.replace("12 19","20 19"),REQ.replace("tactic","../../etc"),
                      REQ.replace(RUN,"../bad"),REQ.replace("0,1,2","9"),"X"*161,
                      REQ.replace(" 1 43 "," 2147483648 43 ")):
            with self.subTest(frame=frame),self.assertRaises(ValueError):
                parse_request(frame)
    def test_reject_invalid_candidate(self):
        req = parse_request(REQ)
        for candidate in (3,True,"1",-1):
            with self.assertRaises(ValueError):
                marker_name(req,candidate)
    def test_reject_other_run(self):
        with tempfile.TemporaryDirectory() as root:
            publisher = Publisher(Path(root),"aaaaaaaaaaaaaaaa")
            with self.assertRaises(ValueError):
                publisher.publish(parse_request(REQ),1)
    def test_reject_public_mailbox(self):
        with tempfile.TemporaryDirectory() as root:
            publisher = Publisher(Path(root),RUN)
            os.chmod(publisher.directory,0o755)
            with self.assertRaises(ValueError):
                publisher.publish(parse_request(REQ),1)
