import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from independent_menu import is_shop, ShopRecovery

SHOP = {"msg":"ui-stack","items":[{"msg":"menu","tag":"shop",
    "title":{"text":"<white>Welcome to Tayhoc's Weapon Shop! What would you like to do?"},
    "more":"[<white>Esc<lightgrey>] exit"}]}

class ShopTests(unittest.TestCase):
    def test_exact_shop_only(self):
        self.assertTrue(is_shop(SHOP))
        for value in (None, {}, {"msg":"ui-stack","items":[]},
                       {"msg":"ui-stack","items":[SHOP["items"][0],{"msg":"menu","tag":"confirm"}]}):
            self.assertFalse(is_shop(value))
        for key,value in (("tag","inventory"),("title",{"text":"Choose an item"}),("more","[a] select")):
            obj=copy.deepcopy(SHOP)
            obj["items"][0][key]=value
            self.assertFalse(is_shop(obj))

    def test_recovery_requires_current_stalled_active_shop(self):
        for result,active,activity,expected in [("SHOP",True,0,True),("CLEAR",True,0,False),
                                               ("SHOP",False,0,False),("SHOP",True,5,False)]:
            p=Mock(); p.poll.return_value=0; p.communicate.return_value=(result,None)
            r=ShopRecovery(Path("/tmp"),"MilaNext",8083,Path("/tmp"),Path("/tmp/python"))
            with patch("independent_menu.Path.is_socket",return_value=True), patch("independent_menu.subprocess.Popen",return_value=p), patch("independent_menu.escape_shop",return_value=True) as send:
                self.assertFalse(r.tick(4,0,True,"explore turn=10"))
                self.assertEqual(r.tick(5,activity,active,"explore turn=10"),expected)
                self.assertEqual(send.call_count,int(expected))
                r.close()

    def test_no_probing_during_combat_or_progress_or_pause(self):
        r=ShopRecovery(Path("/tmp"),"MilaNext",8083,Path("/tmp"),Path("/tmp/python"))
        with patch("independent_menu.Path.is_socket",return_value=True), patch("independent_menu.subprocess.Popen") as start:
            for now,activity,active,action in [(3,0,True,"explore"),(8,0,False,"explore"),(8,0,True,"attack")]:
                self.assertFalse(r.tick(now,activity,active,action))
            start.assert_not_called()

    def test_stopping_can_close_confirmed_shop_and_attempts_are_bounded(self):
        p=Mock(); p.poll.return_value=0; p.communicate.return_value=("SHOP",None)
        r=ShopRecovery(Path("/tmp"),"MilaNext",8083,Path("/tmp"),Path("/tmp/python"))
        with patch("independent_menu.Path.is_socket",return_value=True), patch("independent_menu.subprocess.Popen",return_value=p), patch("independent_menu.escape_shop",return_value=True) as send:
            for t in (4,5,10,11,16,17,22,23):
                r.tick(t,0,True,"attack",stopping=True)
            self.assertEqual(send.call_count,3)
