import io
import contextlib
import os
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import launcher

DEAD=b"v=0.35.0:name=MilaHybrid:place=Lair::1:hp=0:mhp=18:ktyp=mon:killer=a kobold:end=20261129124107S\n"
RESULT=dict(code=0,has_save=False,saved=None,error=False,death=True)
SAVED=dict(RESULT,has_save=True,saved=42,death=False)
ONCE=launcher.RestartChoice.ONCE
STOP=launcher.RestartChoice.STOP
PERMANENT=launcher.RestartChoice.PERMANENT
class RestartTests(unittest.TestCase):
    def setUp(self):
        launcher.STOP=False
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr,launcher,"STOP",False)
        self.path=Path(self.temp.name)
        self.args=SimpleNamespace(paused=False,self_test=False)

    def test_native_fresh_death_only(self):
        log=self.path/"logfile"
        cursor=launcher.score_cursor(log)
        self.assertIsNone(cursor)
        log.write_bytes(DEAD)
        self.assertTrue(launcher.death_since(log,cursor,"MilaHybrid"))
        self.assertFalse(launcher.death_since(log,cursor,"Mila"))
        cursor=launcher.score_cursor(log)
        self.assertFalse(launcher.death_since(log,cursor,"MilaHybrid"))
        for row in (DEAD.replace(b"hp=0",b"hp=18"),DEAD.replace(b"ktyp=mon",b"ktyp=quit"),DEAD.rstrip(),b"malformed\n"):
            log.write_bytes(DEAD)
            with log.open("ab") as f:f.write(row)
            self.assertFalse(launcher.death_since(log,cursor,"MilaHybrid"))
        log.write_bytes(DEAD)
        with log.open("ab") as f:f.write(DEAD.replace(b"hp=0",b"hp=-1"))
        self.assertTrue(launcher.death_since(log,cursor,"MilaHybrid"))
        log.rename(self.path/"old")
        log.write_bytes(DEAD*2)
        self.assertFalse(launcher.death_since(log,cursor,"MilaHybrid"))

    def test_yes_then_no(self):
        with patch.object(launcher,"run_game",side_effect=[RESULT,RESULT]) as run, patch.object(launcher,"ask_restart",side_effect=[ONCE,STOP]) as ask:
            self.assertEqual(launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123),0)
            self.assertEqual(run.call_count,2); self.assertEqual(ask.call_count,2)
            self.assertTrue(all(c.args[-1] is True and c.kwargs["lockfd"]==123 for c in run.call_args_list))

    def test_no_prompt_on_save_quit_crash_or_error(self):
        for result in (dict(RESULT,has_save=True),dict(RESULT,saved=15),dict(RESULT,death=False),
                       dict(RESULT,code=-9),dict(RESULT,error=True)):
            with self.subTest(result=result), patch.object(launcher,"run_game",return_value=result) as run, patch.object(launcher,"ask_restart") as ask:
                launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
                run.assert_called_once();ask.assert_not_called()

    def test_stop_after_death_and_wait(self):
        def stop(*args,**kwargs):
            launcher.STOP=True
            return RESULT
        with patch.object(launcher,"run_game",side_effect=stop) as run,patch.object(launcher,"ask_restart") as ask:
            launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
            run.assert_called_once();ask.assert_not_called()
        launcher.STOP=False
        def ask_stop():
            launcher.STOP=True
            return PERMANENT
        with patch.object(launcher,"run_game",return_value=RESULT) as run,patch.object(launcher,"ask_restart",side_effect=ask_stop):
            launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
            run.assert_called_once()

    def test_restored_save_while_waiting(self):
        def restore():
            (self.path/"Existing.cs").write_bytes(b"untouched")
            return ONCE
        with patch.object(launcher,"run_game",return_value=RESULT) as run,patch.object(launcher,"ask_restart",side_effect=restore):
            launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
            run.assert_called_once()
            self.assertEqual((self.path/"Existing.cs").read_bytes(),b"untouched")

    def test_prompt_yes_no_invalid_eof_noninteractive_signal(self):
        class Input(io.StringIO):
            def isatty(self): return True
        for line,value in [("J\n",ONCE),("\n",ONCE),("n\n",STOP),("x\nJA\n",ONCE),("P\n",PERMANENT),("dauerhaft\n",PERMANENT),("x\np\n",PERMANENT),("",STOP)]:
            stdin=Input(line)
            with patch.object(launcher.sys,"stdin",stdin),patch.object(launcher.select,"select",return_value=([stdin],[],[])):
                self.assertEqual(launcher.ask_restart(),value)
        with patch.object(launcher.sys,"stdin",io.StringIO("J\n")):
            self.assertIs(launcher.ask_restart(),STOP)
        def signal(*args):
            launcher.STOP=True
            return ([],[],[])
        with patch.object(launcher.sys,"stdin",Input("")),patch.object(launcher.select,"select",side_effect=signal):
            self.assertIs(launcher.ask_restart(),STOP)

    def test_permanent_after_first_death_unpauses_new_games(self):
        self.args.paused=True
        with patch.object(launcher,"run_game",side_effect=[RESULT,RESULT,RESULT,SAVED]) as run, patch.object(launcher,"ask_restart",return_value=PERMANENT) as ask:
            self.assertEqual(launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123),0)
            self.assertEqual(run.call_count,4)
            ask.assert_called_once()
            self.assertEqual([x.kwargs["paused"] for x in run.call_args_list],[True,False,False,False])

    def test_permanent_cli_flag_never_prompts(self):
        self.args.permanent=True
        with patch.object(launcher,"run_game",side_effect=[RESULT,RESULT,SAVED]) as run,patch.object(launcher,"ask_restart") as ask:
            self.assertEqual(launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123),0)
            self.assertEqual(run.call_count,3)
            ask.assert_not_called()

    def test_permanent_stop_signal_saves_current_game_and_no_restart(self):
        self.args.permanent=True
        results=iter([RESULT,SAVED])
        def run(*a,**kw):
            result=next(results)
            if result is SAVED:launcher.request_stop(2,None)
            return result
        with patch.object(launcher,"run_game",side_effect=run) as game,patch.object(launcher,"ask_restart") as ask:
            self.assertEqual(launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123),0)
            self.assertEqual(game.call_count,2);ask.assert_not_called()

    def test_permanent_never_restarts_on_unconfirmed_or_error(self):
        for result in (SAVED,dict(RESULT,death=False),dict(RESULT,code=-9),dict(RESULT,error=True)):
            with self.subTest(result=result),patch.object(launcher,"run_game",side_effect=[RESULT,result]) as game,patch.object(launcher,"ask_restart",return_value=PERMANENT) as ask:
                launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
                self.assertEqual(game.call_count,2);ask.assert_called_once()

    def test_permanent_restored_save_between_games_is_preserved(self):
        self.args.permanent=True
        def run(*a,**kw):
            (self.path/"Restored.cs").write_bytes(b"restore")
            return RESULT
        with patch.object(launcher,"run_game",side_effect=run) as game,patch.object(launcher,"ask_restart") as ask:
            launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
            game.assert_called_once();ask.assert_not_called()
        self.assertEqual((self.path/"Restored.cs").read_bytes(),b"restore")

    def test_permanent_signal_at_restart_boundary(self):
        self.args.permanent=True
        checks=0
        def savefiles(*a):
            nonlocal checks
            checks+=1
            if checks==2:launcher.request_stop(2,None)
            return []
        with patch.object(launcher,"run_game",return_value=RESULT) as game,patch.object(launcher,"savefiles",side_effect=savefiles),patch.object(launcher,"ask_restart") as ask:
            launcher.play_session(self.args,{},self.path,self.path,True,lockfd=123)
            game.assert_called_once();ask.assert_not_called()

    def test_main_service_context_one_warmup_for_two_runs(self):
        events=[]
        @contextmanager
        def service(conf):
            events.append("start")
            self.assertEqual(conf["advisor"]["keep_alive"],-1)
            try:yield
            finally:events.append("stop")
        def run(*args,**kwargs):
            self.assertEqual(events[0],"start")
            events.append("game")
            return RESULT
        def prepare(game,saves,data):
            game.mkdir();saves.mkdir(exist_ok=True)
        fake=self.path/"crawl";fake.touch()
        with patch.object(launcher,"WEB_EXEC",fake),patch.object(launcher,"DATA",self.path),patch.object(launcher,"web_service",return_value=contextlib.nullcontext()),patch.object(launcher,"ROOT",self.path),patch.object(launcher,"prepare",side_effect=prepare),patch.object(launcher,"temporary_service",side_effect=service),patch.object(launcher,"QwenAdvisor") as qwen,patch.object(launcher,"run_game",side_effect=run),patch.object(launcher,"ask_restart",side_effect=[ONCE,STOP]),patch.object(launcher.sys,"argv",["launcher"]),patch.dict(os.environ,{"DISPLAY":":test"}),patch.object(launcher.signal,"signal"):
            qwen.return_value.choose.return_value=SimpleNamespace(status="ok",elapsed_ms=1)
            self.assertEqual(launcher.main(),0)
            qwen.return_value.choose.assert_called_once()
        self.assertEqual(events,["start","game","game","stop"])
