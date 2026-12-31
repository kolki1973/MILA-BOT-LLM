"""Private external WebTiles watcher, using the existing native 0.35 server."""
import importlib.util
import os
from pathlib import Path
import sys
from collections import OrderedDict

ROOT=Path(__file__).resolve().parent/"native-web/crawl-ref/source"
WEB=ROOT/"webserver"
game=Path(sys.argv[1]).resolve()
port=int(sys.argv[2])
runtime=game/"web"
for name in ("socket","ttyrec","inprogress"):
    (runtime/name).mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(WEB))
spec=importlib.util.spec_from_file_location("hybrid_web_config",WEB/"config.py")
cfg=importlib.util.module_from_spec(spec)
spec.loader.exec_module(cfg)
cfg.server_path=str(runtime)
cfg.static_path=str(WEB/"static")
cfg.template_path=str(WEB/"templates")
cfg.password_db=str(runtime/"passwd.db3")
cfg.settings_db=str(runtime/"settings.db3")
cfg.dgl_status_file=str(runtime/"status")
cfg.bind_address="127.0.0.1"
cfg.bind_port=port
cfg.bind_pairs=[("127.0.0.1",port)]
cfg.dgl_mode=True
cfg.watch_socket_dirs=True
cfg.allow_anon_spectate=True
cfg.enable_ttyrecs=False
cfg.use_game_yaml=False
cfg.games=OrderedDict(independent=dict(name="MilaNext",crawl_binary=str(ROOT/"crawl"),
    rcfile_path=str(game/"rc"),macro_path=str(game/"macros"),morgue_path=str(game/"morgue"),
    socket_path=str(runtime/"socket"),inprogress_path=str(runtime/"inprogress"),
    ttyrec_path=str(runtime/"ttyrec"),client_path=str(WEB/"game_data"),
    dir_path=str(game),show_save_info=False,morgue_url=None,allowed_with_hold=True))
os.chdir(ROOT)
from webtiles import config,server
config.init_config_from_module(cfg)
sys.argv=[sys.argv[0],"--no-daemon","--no-pidfile","--logfile","-"]
server.run()
