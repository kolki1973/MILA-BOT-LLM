import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import subprocess
import socket
from launcher import rc_for, ROOT, archive_saves, savefiles, acknowledge_dead_web, score_cursor
from bridge.protocol import Request
from dataclasses import replace

class IndependentTests(unittest.TestCase):
    def test_policy(self):
        subprocess.run(["lua","lua/independent/test.lua"],cwd=ROOT,check=True)
    def test_native_callbacks(self):
        subprocess.run(["lua","lua/independent/hooks_test.lua"],cwd=ROOT,check=True)
    def test_separate_rc(self):
        with tempfile.TemporaryDirectory() as d:
            game=Path(d)
            (game/"rc").mkdir()
            args=SimpleNamespace(independent=True,self_test=True)
            rc=rc_for(game,"0123456789abcdef",args,{"minimum_turn_interval":30},probe=True)
            text=rc.read_text()
            self.assertIn("MILA_NEXT_PROBE = true",text)
            self.assertIn("lua_file = rc/mila_game.lua",text)
            self.assertNotIn("include = mb.lua",text)
            self.assertFalse((game/"rc/mb.lua").exists())
            self.assertEqual((game/"rc/mila_policy.lua").read_bytes(),
                             (ROOT/"lua/independent/policy.lua").read_bytes())
            self.assertEqual((game/"rc/mila_game.lua").read_bytes(),
                             (ROOT/"lua/independent/game.lua").read_bytes())
    def test_independent_code_uses_no_legacy(self):
        for p in (ROOT/"lua/independent").glob("*.lua"):
            source=p.read_text()
            self.assertNotIn("lua/ported",source)
            self.assertNotIn("lua/source",source)
            self.assertNotIn("qw.lua",source)


    def test_web_fresh_protects_prior_save(self):
        with tempfile.TemporaryDirectory() as d:
            g=Path(d)
            (g/"web").mkdir(); (g/"rc").mkdir()
            (g/"MilaNext.cs").write_bytes(b"test save")
            (g/"rc/mb.rc.persist").write_text("memory")
            archive_saves(g,g)
            self.assertEqual(savefiles(g),[])
            copies=list((g/"archive").glob("*/saves/MilaNext.cs"))
            self.assertEqual(len(copies),1)
            self.assertEqual(copies[0].read_bytes(),b"test save")
            self.assertEqual((copies[0].parents[1]/"mb.rc.persist").read_text(),"memory")

    def test_shop_offer_validation(self):
        r=Request(run="0123456789abcdef",seq=1,turn=20,hp=20,max_hp=20,reason="shop",
                  candidates=(0,28),level="D:1",xl=2,visible_enemies=0,danger=False,
                  context={"gold":50,"shop_items":[{"candidate":28,"name":"scroll of blinking","price":35,"owned":0}]})
        r.validate()
        for bad in (replace(r,danger=True),replace(r,context={"gold":20,"shop_items":r.context["shop_items"]}),
                    replace(r,candidates=(0,18))):
            with self.assertRaises(ValueError): bad.validate()

    def test_dead_web_ack_only_after_new_death_and_no_save(self):
        with tempfile.TemporaryDirectory(prefix="mila-") as d:
            g=Path(d)
            (g/"web/socket").mkdir(parents=True)
            xlog=g/"logfile"
            xlog.write_text("name=MilaNext:end=old:ktyp=mon:hp=-1\n")
            cursor=score_cursor(xlog)
            with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as receiver:
                receiver.bind(str(g/"web/socket/MilaNext:independent.sock"))
                receiver.settimeout(.2)
                self.assertFalse(acknowledge_dead_web(g,g,xlog,cursor,"MilaNext"))
                with xlog.open("a") as out:
                    out.write("name=MilaNext:end=new:ktyp=mon:hp=-2\n")
                save=g/"MilaNext.cs"
                save.write_text("saved")
                self.assertFalse(acknowledge_dead_web(g,g,xlog,cursor,"MilaNext"))
                save.unlink()
                self.assertTrue(acknowledge_dead_web(g,g,xlog,cursor,"MilaNext"))
                self.assertEqual(receiver.recv(100),b'{"msg":"key","keycode":27}')
