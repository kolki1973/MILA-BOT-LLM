local p=assert(loadfile("lua/independent/policy.lua"))()
local count=0
local function check(x,msg) assert(x,msg);count=count+1 end
local function state(extra)
  local s={hp=20,max_hp=20,safe=true,enemies={},here={},may_ascend=true}
  s.grid=function(x,y) if math.abs(x)<=4 and math.abs(y)<=4 then return {walk=true,up=x==-3 and y==0,down=x==3 and y==0} end end
  for k,v in pairs(extra or {}) do s[k]=v end
  return s
end
check(p.decide(state()).kind=="explore","explore")
check(p.decide(state{hp=12}).kind=="rest","rest")
check(p.decide(state{explored=true,here={down=true}}).kind=="down","descent confirmed")
check(p.decide(state{here={down=true}}).kind=="explore","no premature descent")
local a=p.decide(state{explored=true});check(a.kind=="move" and a.dx==1,"path to down")
local enemy={x=1,y=0,threat=2,attackable=true}
a=p.decide(state{hp=8,enemies={enemy},here={up=true}});check(a.kind=="up","emergency stairs")
a=p.decide(state{hp=8,enemies={enemy}});check(a.kind=="move" and a.dx==-1,"retreat")
a=p.decide(state{enemies={enemy}});check(a.kind=="attack","normal combat")
a=p.decide(state{invisible=true,here={up=true}});check(a.kind=="up","invisibility")
a=p.decide(state{invisible=true,grid=function()return nil end});check(a.kind=="pause","no blind attack")
a=p.decide(state{poisoned=true,cure="b"});check(a.kind=="drink" and a.slot=="b","curing")
local choices
a,choices=p.decide(state{hp=10,enemies={{x=2,y=0,threat=2,attackable=true}},heal="a",ranged=true});check(choices[1] and choices[12],"offered actions")
check(p.choose(a,choices,12).slot=="a","checked advice")
check(p.choose(a,choices,999)==a and p.choose(a,choices,0)==a,"reject other advice")
a=p.decide(state{explored=true,safe=false,here={down=true}});check(a.kind~="down","unsafe descent blocked")
a=p.decide(state{enemies={{x=2,y=0,threat=2,petrify=true,attackable=true}}});check(a.kind=="move","early petrify retreat")
check(p.exploration_result("Done exploring.")=="complete","complete level")
check(p.exploration_result("Partly explored, can't reach some items and places.")=="partial","unreachable completion")
check(p.exploration_result("You see a goblin.")==nil,"no fake completion")
local buy,choices,ids=p.shop_choices({{name="scroll of blinking",price=40,slot="a"},{name="potion of curing",price=10,slot="b"},{name="potion of heal wounds",price=200,slot="c"}},{},100)
check(buy.slot=="a" and choices[31].slot=="b" and not choices[30],"shop budget and priority")
buy=p.shop_choices({{name="scroll of blinking",price=40,slot="a"}},{["scroll of blinking"]=2},100)
check(buy==nil,"no duplicate stock beyond quota")
a=p.decide(state{explored=true,seek_shop=true,grid=function(x,y) if math.abs(x)<=4 and math.abs(y)<=4 then return {walk=true,unvisited_shop=x==-2 and y==0,down=x==3 and y==0} end end})
check(a.kind=="move" and a.dx==-1 and a.reason=="shop","safe shop before descent")
check(p.decide(state{hp=11,enemies={enemy},can_read=true,butterflies="B"}).slot=="B","known escape scroll before lethal pursuit")
check(p.decide(state{hp=5,enemies={enemy},heal="a",can_read=true,butterflies="B"}).slot=="a","critical healing before Qwen")
check(p.decide(state{hp=11,enemies={enemy},can_read=true,teleport="t"}).slot=="t","early teleport")
a=p.decide(state{hp=11,enemies={enemy},can_read=true,teleport="t",teleporting=true})
check(a.kind~="read","no redundant teleport")
a=p.decide(state{invisible=true,sinv_ring=10,sinv_ring_open=true})
check(a.kind=="equip" and a.slot==10,"emergency see invisible")
a=p.decide(state{invisible=true,sinv_ring=10,sinv_remove=11})
check(a.kind=="remove" and a.slot==11,"checked ring replacement")
a=p.decide(state{hp=8,invisible=true,here={up=true},confused=true})
check(a.kind~="up","no illegal ascent while confused")
a=p.decide(state{hp=10,enemies={{x=1,y=0,attackable=true,wounds=5}}})
check(a.kind=="attack","finish almost-dead pursuing single foe")
check(p.ranged_score(18,19,7,true)>p.ranged_score(9,13,0,false)*1.12,"strong ranged upgrade")
check(p.ranged_score(9,13,0,false)==p.ranged_score(9,13,0,false),"duplicate weapon same score")
check(p.armour_score(3,4,0)<p.armour_score(5,4,0),"armour value considers base AC")
check(p.price_slot({{price=40},{price=10},{price=20}},40)=="c","shop unique sorted price letter")
check(p.price_slot({{price=40},{price=40}},40)==nil,"shop ambiguous price not purchased")
local screen=state{hp=4,safe=false,enemies={{x=3,y=0,range=1}},butterfly_screen=5,grid=function()return nil end}
check(p.decide(screen).kind=="wait","one turn behind screen outside known enemy reach")
screen.screen_waits=3
check(p.decide(screen).kind=="pause","bounded screen waiting")
screen.screen_waits=0;screen.enemies[1].range=5
check(p.decide(screen).kind=="pause","never wait in known enemy range")
check(p.decide(state{hp=8,caught=true,immobile=true,enemies={enemy}}).kind=="struggle","free from web before ranged attack")
check(p.decide(state{hp=5,caught=true,heal="a",immobile=true}).slot=="a","heal while caught if critical")
local blocked=state{hp=17,max_hp=18,safe=false,enemies={{x=3,y=0,range=1,attackable=false}},butterfly_screen=5,grid=function()return nil end}
check(p.decide(blocked).kind=="wait","healthy blocked attack behind butterflies")
blocked.screen_waits=23
check(p.decide(blocked).kind=="wait","bounded normal screen wait")
blocked.screen_waits=24
check(p.decide(blocked).kind=="pause","normal wait exhausted")
blocked.screen_waits=0;blocked.enemies[1].range=3
check(p.decide(blocked).kind=="pause","normal wait not within enemy reach")
blocked.enemies[1].range=1;blocked.butterfly_screen=0
check(p.decide(blocked).kind=="pause","no screen no wait")
blocked.butterfly_screen=5;blocked.poisoned=true
check(p.decide(blocked).kind=="pause","no screen wait while poisoned")
blocked.poisoned=false;blocked.enemies[1].range=nil
check(p.decide(blocked).kind=="pause","no screen wait with unknown reach")
blocked.enemies={{x=5,y=0,range=7,threat=1,attackable=false}};blocked.hp=18
check(p.decide(blocked).kind=="wait","brief monitored distant weak ranged pressure")
blocked.hp_loss=1
check(p.decide(blocked).kind=="pause","stop waiting after damage")
blocked.hp_loss=0;blocked.enemies[1].threat=2
check(p.decide(blocked).kind=="pause","no risky waits for stronger foes")
blocked.enemies[1].threat=1;blocked.screen_waits=8
check(p.decide(blocked).kind=="pause","pressure waiting separately bounded")
check(p.fallback(state{hp=14}).kind=="wait","recover without human input")
check(p.fallback(state{safe=false,invisible=true,grid=function()return nil end}).kind=="wait","blocked invisible fallback")
check(p.fallback(state{safe=false,enemies={enemy}}).kind=="attack","fallback attack")
check(p.exploration_result("Partly explored, unvisited transporter.")=="partial-transporter","transporter optional")
check(p.exploration_result("Partly explored, unopened runed door.")=="partial-runed-door","runed vault optional")
check(p.exploration_result("Partly explored, unvisited transporter and unopened door.")==nil,"ordinary door remains unresolved")
check(p.exploration_result("Partly explored, something unknown.")==nil,"unknown reason not confirmation")
local r=p.retreat_record(nil,100,true)
check(r.count==1 and r.hold_until==112 and r.blocked_until==160,"first retreat cooldown")
r=p.retreat_record(r,104,true)
check(r.count==2 and r.hold_until==128 and r.blocked_until==224,"quick repeat increases cooldown")
r=p.retreat_record(r,108,false)
check(r.count==1,"nonquick retreat resets escalation")
local legacy={count=3,hold_until=4235,blocked_until=4379,prefer_until=4919}
local hold,blocked,global,retry=p.stair_constraints(legacy,4240,false)
check(not hold and not blocked and not global and not retry,"lost legacy stair anchor releases global blockade after recovery")
hold,blocked,global,retry=p.stair_constraints(legacy,4220,false)
check(hold and blocked and global,"legacy unknown return retains initial recovery hold")
legacy.return_entry="stone_stairs_down_II"
hold,blocked,global,retry=p.stair_constraints(legacy,4240,false)
check(not hold and blocked and not global and not retry,"known feature survives teleport and blocks only return stair")
check(p.return_stair(legacy,false,false,"stone_stairs_down_II"),"lost anchor matches persisted stair feature")
check(not p.return_stair(legacy,false,false,"stone_stairs_down_I"),"alternative stair remains available")
check(not p.return_stair(legacy,true,false,"stone_stairs_down_II"),"when anchored use precise coordinates")
hold,blocked,global,retry=p.stair_constraints(legacy,4247,false)
check(blocked and retry,"bounded retry opens after initial hold plus twelve turns")
local sole={walk=true,down=true,down_blocked=true}
local retry_state=state{explored=true,here=sole,descent_blocked=true,descent_retry=true,
    grid=function(x,y) if x==0 and y==0 then return sole end end}
check(p.decide(retry_state).kind=="down","recovered retry does not wait on sole stair")
retry_state.descent_retry=false
check(p.decide(retry_state).kind=="wait","sole stair still protected during bounded initial delay")
retry_state.descent_retry=true
retry_state.grid=function(x,y) if y==0 and x>=0 and x<=3 then
    return {walk=true,down=x==0 or x==3,down_blocked=x==0} end end
check(p.decide(retry_state).kind=="move","even after retry delay prefer alternate stair")

local function stairs(x,y)
  if math.abs(x)>4 or math.abs(y)>4 then return end
  return {walk=true,down=(x==0 and y==0) or (x==3 and y==0),down_blocked=x==0 and y==0}
end
local retreat=state{explored=true,here=stairs(0,0),grid=stairs,descent_hold=true,descent_blocked=true}
a=p.decide(retreat)
check(a.kind=="move" and a.dx==1,"alternate stair instead of immediate return")
retreat.here={down=true};retreat.grid=function(x,y) if x==0 and y==0 then return {walk=true,down=true} end end
check(p.decide(retreat).kind=="wait","global hold blocks even alternative descent")
retreat.descent_hold=false
check(p.decide(retreat).kind=="down","different stair opens after initial hold")
retreat.here={down=true,down_blocked=true}
retreat.grid=function(x,y) if x==0 and y==0 then return retreat.here end end
check(p.decide(retreat).kind=="wait","blocked sole stair waits autonomously")
retreat.here={up=true};retreat.safe=false;retreat.invisible=true
check(p.decide(retreat).kind=="up","emergency ascent ignores cooldown")
check(p.fallback(state{here={down=true}}).kind~="down","fallback cannot descend before confirmation")
check(p.fallback(state{here={up=true}}).kind~="up","no peaceful fallback ascent")
a=p.fallback(state{visits=function(x,y) return x==1 and y==0 and 0 or 4 end})
check(a.kind=="move" and a.dx==1 and a.dy==0,"avoid previously visited recovery squares")
a=p.fallback(state{grid=function(x,y) if math.abs(x)<=4 and math.abs(y)<=4 then return {walk=true,frontier=x==3 and y==0} end end})
check(a.kind=="move" and a.dx==1 and a.reason=="reachable frontier","target new frontier")
local preferred=state{explored=true,here={down=true,down_avoid=true},
  grid=function(x,y) if math.abs(x)<=4 and math.abs(y)<=4 then
    return {walk=true,down=(x==0 and y==0) or (x==3 and y==0),down_avoid=x==0 and y==0}
  end end}
check(p.decide(preferred).kind=="move","prefer alternate after hard cooldown")
preferred.grid=function(x,y) if x==0 and y==0 then return preferred.here end end
check(p.decide(preferred).kind=="down","allow only known stair after cooldown")
check(p.pace("Speed: 100%","fast",10)>1.4,"visible haste detected")
check(p.pace("Speed: 120% (travel: 150%)","",10)==1.5,"explicit travel speed")
check(p.pace("","",7)<1,"hasted player can separate")
check(p.pace("Speed: 100%","slow",10)<1,"slowed monster")
local duvessa={x=1,y=0,name="Duvessa",threat=2,pace=1.5,attackable=true,nettable=true,wounds=2}
local dowan={x=2,y=1,name="Dowan",threat=2,pace=1,attackable=true,wounds=1}
local function far_stair(x,y)
    if math.abs(x)<=14 and math.abs(y)<=14 then return {walk=true,up=x==-12 and y==0} end
end
local chase=state{hp=40,max_hp=57,safe=false,ranged=true,enemies={duvessa,dowan},
  grid=far_stair,can_read=true,pursuit_steps=2,pursuit_damage=7,net=6}
a,choices=p.decide(chase)
check(a.kind=="net" and a.slot==6 and a.x==1,"Duvessa case uses known net rather than fatal run")
check(choices==nil,"urgent checked pursuit decision cannot be overridden by Qwen")
chase.net=nil;chase.teleport="t"
check(p.decide(chase).slot=="t","teleport before HP critically low")
chase.teleport=nil;chase.haste="h"
check(p.decide(chase).slot=="h","known haste under fast pursuit")
chase.haste=nil
a,choices=p.decide(chase)
check(a.kind=="attack" and a.x==1 and not choices,"stand and fight when long escape is worse")
chase.hp=15;chase.heal="a"
check(p.decide(chase).slot=="a","critical known healing")
chase.hp=40;chase.heal=nil;chase.here={up=true}
check(p.decide(chase).kind=="up","actual nearby stair remains valid")
chase.here={};chase.grid=function(x,y) if math.abs(x)<=4 and math.abs(y)<=4 then return {walk=true,up=x==-1 and y==0} end end
check(p.decide(chase).kind=="move","short survivable retreat remains valid")
check(p.discovery_allowed(state{explored=true,exploration_result="complete",can_read=true}),"read stacked unknown scroll only after exploration")
check(not p.discovery_allowed(state{explored=false,can_read=true}),"no exploration-time unknown scroll tests")
check(not p.discovery_allowed(state{explored=true,exploration_result="complete",can_read=true,teleporting=true}),"no discovery while teleport pending")
check(not p.discovery_allowed(state{explored=true,exploration_result="complete",can_read=true,enemies={enemy}}),"no unknown scroll during combat")
check(not p.discovery_allowed(state{explored=true,exploration_result="partial-transporter",can_read=true}),"skip discovery on partly explored floors")
check(not p.poison_danger(state{poisoned=true,hp=19,poison_survival=17}),"save cure for more serious poison")
check(p.poison_danger(state{poisoned=true,hp=19,poison_survival=5}),"forecast catches dangerous poison")
check(p.decide(state{hp=15,poisoned=true,poison_survival=0,cure="c",heal="h"}).slot=="c","cure lethal poison before HP loss")
check(p.decide(state{hp=15,poisoned=true,poison_survival=0,heal="h"}).slot=="h","known heal if lethal poison and no cure")
check(p.decide(state{hp=19,poisoned=true,poison_survival=17,cure="c"}).kind=="wait","monitor mild poison in safety")
check(p.decide(state{hp=12,poisoned=true,poison_survival=0,here={up=true}}).kind=="wait","poison alone does not trigger stair loop")
-- Regression: the real saved D:1 game oscillated between two cells because
-- remembered plants were accepted as route tiles whenever outside LOS.
local plant={is_stationary=function()return true end}
local mobile={is_stationary=function()return false end}
check(p.remembered_obstacle({monster=plant}),"remember plant outside sight")
check(not p.remembered_obstacle({monster=mobile}),"no stale mobile obstacle")
check(not p.remembered_obstacle({monster=plant,visible=true}),"visible occupancy uses current observation")
check(not p.remembered_obstacle({}),"empty memory cell")
local function points(xs)
    local history={}
    for _,x in ipairs(xs) do history[#history+1]={x=x,y=0} end
    return history
end
check(not p.navigation_loop(points{0,1,0}),"single backtrack is not a loop")
check(not p.navigation_loop(points{0,1,2,3,4,5}),"steady progress is not a loop")
local edges,period=p.navigation_loop(points{0,1,0,1,0})
check(period==2 and edges[p.edge_key(0,0,1,0)],"detect repeated A-B pendulum")
edges,period=p.navigation_loop({{x=0,y=0},{x=1,y=0},{x=1,y=1},{x=0,y=0},{x=1,y=0},{x=1,y=1},{x=0,y=0}})
check(period==3 and edges[p.edge_key(1,1,0,0)],"detect longer closed cycle")
local nav={x=0,y=0,visits=points{0,1,0,1,0}}
check(p.note_navigation(nav,100)==2 and nav.avoid[p.edge_key(0,0,1,0)]==180,"migrate actual old-save position history")
check(not p.note_navigation(nav,100),"do not detect the same loop twice during one turn")
p.note_navigation(nav,180)
check(not next(nav.avoid),"loop-edge detours expire")
local function corridor(x,y)
    if y==0 and x>=0 and x<=3 or y==1 and x>=-1 and x<=3 or x==-1 and y==0 then
        return {walk=true,down=x==3 and y==0}
    end
end
local avoid_cycle=function(x,y,a,b) return p.edge_key(x,y,a,b)~=p.edge_key(0,0,1,0) end
local detour=state{explored=true,grid=corridor,nav_edge_ok=avoid_cycle}
a=p.decide(detour)
check(a.kind=="move" and a.navigation and not (a.dx==1 and a.dy==0),"route around blocked edge rather than waiting")
local only_exit=state{explored=true,grid=function(x,y) if y==0 and x>=0 and x<=3 then return {walk=true,down=x==3} end end,nav_edge_ok=avoid_cycle}
a=p.decide(only_exit)
check(a.kind=="move" and a.dx==1,"only usable exit remains available")
local alternatives=state{explored=true,grid=function(x,y)
    if y==0 and x>=-2 and x<=3 then return {walk=true,down=x==3 or x==-2} end end,nav_edge_ok=avoid_cycle}
a=p.decide(alternatives)
check(a.kind=="move" and a.dx==-1,"alternate downstairs preferred over cycling")
local combat=state{hp=8,enemies={enemy},nav_edge_ok=function()return false end}
a=p.decide(combat)
check(a.kind=="move" and a.dx==-1,"loop avoidance never restricts emergency escape")
local reenter=state{explored=true,grid=function(x,y) if y==0 and x>=-1 and x<=2 then return {walk=true} end end,nav_edge_ok=avoid_cycle,
    visits=function(x,y)return x==-1 and 20 or 0 end}
a=p.decide(reenter)
check(a.kind=="move" and a.dx==-1,"recovery prefers new edge even if other edge visited less")
-- Long U-shaped detour, deliberately tiny shared path budget.
local maze={}
for y=0,12 do maze[y]=true;maze[2*512+y]=true end
maze[512+12]=true
local px,py=0,0
local maze_state=state{explored=true,stair_planner={},nav_edge_ok=function()return false end}
maze_state.grid=function(x,y)
    local ax,ay=px+x,py+y
    if ax<0 or ay<0 or not maze[ax*512+ay] then return end
    return {walk=true,down=ax==2 and ay==0}
end
local completed,first_move=false,nil
for turn=1,80 do
    maze_state.stair_frame={x=px,y=py,shape="maze"}
    maze_state.stairs_down={{x=2-px,y=-py}}
    maze_state.here=maze_state.grid(0,0)
    maze_state.path_budget={left=2}
    local route,status=p.reverse_stairs(maze_state)
    check(maze_state.path_budget.left>=0,"reverse route respects shared budget")
    if route and route.d==0 then completed=true;break end
    if route then
        first_move=first_move or route.dy
        px,py=px+route.dx,py+route.dy
    else check(status=="planning","unfinished maze search continues over turns") end
end
check(completed and first_move==1,"full maze route goes away from stair first and reaches it")
maze_state.stair_frame={x=px,y=py,shape="changed"}
maze_state.stairs_down={{x=2-px,y=-py}}
maze_state.path_budget={left=1}
local r=p.reverse_stairs(maze_state)
check(r and r.d==0 and maze_state.stair_planner.signature:find("changed",1,true),"changed geometry replans")
-- A completed but physically isolated room must go via the upper floor.
local sealed=state{explored=true,stairs_down={{x=5,y=0}},
    grid=function(x,y)
        if y==0 and (x>=-2 and x<=1 or x==5) then return {walk=true,up=x==-2,down=x==5} end
    end,path_budget={left=220}}
a=p.decide(sealed)
check(a.kind=="move" and a.dx==-1 and a.reason=="disconnected floor: alternate entry","leave isolated component by reachable upstairs")
sealed.here={up=true};sealed.path_budget={left=220}
a=p.decide(sealed)
check(a.kind=="up" and a.reason=="disconnected floor: alternate entry","ascend from isolated component")
sealed.explored=false;sealed.path_budget={left=220}
check(p.decide(sealed).kind=="explore","do not leave unexplored component")
sealed.explored=true;sealed.path_budget={left=0};sealed.here={up=true}
check(p.decide(sealed).kind~="up","exhausted search budget is not proof of disconnection")
local _,why=p.path(sealed.grid,function(c)return c.down end,nil,nil,nil,{left=220})
check(why=="unreachable","complete search proves disconnected stairs")
local _,limited=p.path(sealed.grid,function(c)return c.down end,nil,nil,nil,{left=1})
check(limited=="budget","bounded search does not prove disconnection")
-- A blink into an inaccessible four-cell pocket with a one-way hatch.
local hatch=state{explored=true,exploration_result="partial",path_budget={left=220},
    grid=function(x,y) if (x==0 or x==1) and (y==0 or y==1) then return {walk=true,hatch_down=x==1 and y==1} end end}
a=p.decide(hatch)
check(a.kind=="move" and a.dx==1 and a.dy==1 and a.reason=="disconnected floor: escape hatch","route to escape hatch from sealed pocket")
hatch.here={hatch_down=true}
hatch.grid=function(x,y) if x==0 and y==0 then return {walk=true,hatch_down=true} end end
hatch.path_budget={left=220}
a=p.decide(hatch)
check(a.kind=="down" and a.reason=="disconnected floor: escape hatch","use escape hatch on isolated tile")
hatch.explored=false;hatch.path_budget={left=220}
check(p.decide(hatch).kind=="explore","do not descend hatch before exploration completes")
hatch.explored=true;hatch.path_budget={left=1}
check(p.decide(hatch).kind~="down","budget exhaustion does not prove hatch necessary")
hatch.path_budget={left=220};hatch.hp=15
check(p.decide(hatch).kind=="rest","heal before one-way hatch")
-- Regression: a visible but sealed-in hostile is not an active threat if
-- Crawl itself confirms both safety and lack of an unobstructed LOS.
check(p.contained_enemy(true,true,false,2,0),"native safe sealed enemy")
check(not p.contained_enemy(false,true,false,2,0),"native unsafe is never suppressed")
check(not p.contained_enemy(true,false,false,2,0),"reachable monster remains a threat")
check(not p.contained_enemy(true,true,true,2,0),"clear LOS remains a threat")
check(not p.contained_enemy(true,true,false,1,0),"adjacent hostile remains a threat")
check(not p.contained_enemy(true,true,false,3,1),"recent damage prevents suppression")
local f1=p.map_frame({{x=-2,y=-4},{x=4,y=1}})
local f2=p.map_frame({{x=-3,y=-5},{x=3,y=0}})
check(f1.shape==f2.shape and f2.x==f1.x+1 and f2.y==f1.y+1,"actual map-relative translation across autoexplore")
local mixed={}
local ab1={x=16,y=35,shape="2803:69:69"};local ab2={x=17,y=36,shape=ab1.shape}
local explore_action={kind="explore"};local retreat_action={kind="move",reason="upstairs"}
check(not p.note_mixed_navigation(mixed,ab1,6386,nil),"start mixed observation")
check(not p.note_mixed_navigation(mixed,ab2,6387,explore_action),"single approach")
check(not p.note_mixed_navigation(mixed,ab1,6388,retreat_action),"one retreat does not trigger")
check(not p.note_mixed_navigation(mixed,ab2,6389,explore_action),"second approach")
check(p.note_mixed_navigation(mixed,ab1,6390,retreat_action)==2 and mixed.retreat,"detect mixed explore/retreat cycle")
check(mixed.avoid[p.edge_key(16,35,17,36)] and mixed.until_turn==6470,"record actual loop edge and bounded recovery")
check(not p.note_mixed_navigation(mixed,ab1,6390,retreat_action),"same-turn retries not counted")
local safe_commit=state{mixed_retreat=true,nav_edge_ok=function()return true end}
a=p.decide(safe_commit)
check(a.kind=="move" and a.dx==-1 and a.reason=="committed retreat","continue retreat when foe leaves sight")
safe_commit.here={up=true}
check(p.decide(safe_commit).kind=="up","complete the committed retreat at stairs")
safe_commit.enemies={enemy};safe_commit.here={}
check(p.decide(safe_commit).kind=="attack","real attackable enemy takes precedence")
safe_commit.hp=5;safe_commit.heal="a"
check(p.decide(safe_commit).kind=="drink","critical heal takes precedence")
p.note_mixed_navigation(mixed,{x=16,y=35,shape="2804:69:69"},6391,explore_action)
check(not next(mixed.avoid) and not mixed.retreat,"new exploration invalidates the old geometry")
local expire={shape=ab1.shape,history={},avoid={test=true},until_turn=20,retreat=true}
p.note_mixed_navigation(expire,ab1,20,nil)
check(not expire.retreat and not next(expire.avoid),"mixed avoidance and commitment expire")
local peace={}
p.note_mixed_navigation(peace,ab1,1,nil)
for i=2,5 do p.note_mixed_navigation(peace,i%2==0 and ab2 or ab1,i,{kind="move",reason="shop"}) end
check(not next(peace.avoid),"pure peaceful cycles remain in existing detector")
check(p.exploration_result("Could not explore, unopened runed door.")=="partial-runed-door","native no-progress optional door completion")
check(p.exploration_result("Could not explore, unvisited transporter.")=="partial-transporter","native no-progress optional transporter completion")
check(not p.exploration_result("Could not explore, unopened runed door and unopened door."),"ordinary door still requires exploration")
check(not p.exploration_result("Could not explore, can't reach some places."),"unknown no-progress not considered explored")
local compiled=p.edge_filter({[p.edge_key(16,35,17,36)]=true},16,35)
check(not compiled(0,0,1,1) and not compiled(1,1,0,0) and compiled(0,0,1,0),"compiled undirected edge filter in relative frame")
check(p.decide(state{explored=true,descent_all_blocked=true}).kind=="wait","known global stair cooldown avoids exhaustive path search")
local neg=p.edge_filter({[p.edge_key(0,-2,0,-1)]=true},0,-2)
check(not neg(0,0,0,1) and neg(0,0,0,-1),"negative-coordinate old loop regression")
-- Bounded shared search including a distant target and no alternate stair.
local budget={left=10}
local wide=function(x,y) if math.abs(x)<=30 and math.abs(y)<=30 then return {walk=true,down=x==25 and y==0} end end
local route=p.path(wide,function(c)return c.down end,nil,nil,nil,budget,function(x,y)return math.max(math.abs(x-25),math.abs(y)) end)
check(route and route.partial and route.dx==1 and budget.left==0,"bounded known-goal partial route")
check(not p.path(wide,function(c)return c.down end,nil,nil,nil,budget),"shared budget stops subsequent search")
local n=0
local no_alt=state{explored=true,descent_blocked=true,here={down=true,down_blocked=true},stairs_down={{x=0,y=0}},
    grid=function(x,y) n=n+1;return {walk=true,down=x==0 and y==0,down_blocked=true} end}
check(p.descent(no_alt).kind=="wait" and n==1,"skip useless full-floor stair search")
local far=state{explored=true,stairs_down={{x=25,y=0}},grid=wide,path_budget={left=10}}
a=p.decide(far)
check(a.kind=="move" and a.dx==1,"limited search makes checked progress toward distant stair")
-- The fatal gnoll example: next turn's healthy normal combat no longer
-- silently discards a model-approved escape, but immediate healing wins.
local gnoll={x=2,y=0,name="gnoll",threat=2,attackable=true,pace=1}
local advised=state{turn=2367,level="D:3",hp=42,max_hp=51,safe=false,ranged=true,enemies={gnoll}}
local oldobs=p.advice_state(advised)
check(p.advice_due(oldobs,nil)=="initial","first emergency advice")
check(not p.advice_due(oldobs,oldobs),"no same-turn consultation")
advised.turn=2368;advised.hp=41
check(not p.advice_due(p.advice_state(advised),oldobs),"minor damage respects cooldown")
advised.turn=2369;advised.hp=32
check(p.advice_due(p.advice_state(advised),oldobs)=="worsening","significant deterioration bypasses cooldown")
advised.turn=2368;advised.hp=41;advised.invisible=true
check(p.advice_due(p.advice_state(advised),oldobs)=="worsening","new invisible threat immediate recheck")
advised.invisible=false;advised.turn=2397;advised.hp=42
check(p.advice_due(p.advice_state(advised),oldobs)=="interval","regular cooldown still applies")
advised.turn=2367
local intent=p.retreat_intent(advised)
advised.turn=2368;advised.qwen_retreat=true
check(p.advance_retreat(intent,advised)==intent,"commitment persists beyond one turn")
a=p.decide(advised)
check(a.kind=="move" and a.dx==-1,"committed retreat before healthy attack")
advised.hp=12;advised.heal="a"
check(p.decide(advised).slot=="a","critical heal overrides commitment")
advised.hp=42;advised.heal=nil;advised.safe=true;advised.enemies={};advised.turn=2369
check(p.advance_retreat(intent,advised)==intent and p.decide(advised).kind=="move","brief safe observation continues retreat")
check(p.advance_retreat(intent,advised)==intent and intent.safe_turns==1,"same turn cannot exhaust commitment")
advised.turn=2370
check(p.advance_retreat(intent,advised)==intent,"second safe observation")
for turn=2371,2375 do
    advised.turn=turn
    check(p.advance_retreat(intent,advised)==intent,"commitment during brief loss of sight")
end
advised.turn=2376
check(not p.advance_retreat(intent,advised),"eight safe observations release commitment")
advised.level="D:2"
check(not p.advance_retreat(intent,advised),"level change releases commitment")
advised.level="D:3";advised.turn=2397
check(not p.advance_retreat(intent,advised),"commitment bounded")
chase.qwen_retreat=true;chase.here={};chase.grid=far_stair;chase.hp=40;chase.heal=nil;chase.net=nil;chase.teleport=nil;chase.haste=nil
check(p.decide(chase).reason=="stand against costly pursuit","commitment cannot force suicidal pursuit")
-- Regression from the 18:34 gnoll/Edmund/Maggie/Duvessa deaths.
local polearm={x=2,y=0,name="gnoll",threat=2,reach=2,range=2,attackable=true,pace=1}
local maggie={x=2,y=0,name="Maggie",threat=3,reach=2,range=7,mesmeriser=true,attackable=true}
local blinkstate=state{hp=9,max_hp=30,can_read=true,ranged=true,enemies={polearm},blink="b",
  blink_range=4,blink_grid=function(x,y) return {walk=x<=-2} end}
a=p.decide(blinkstate)
check(a.kind=="blink" and a.x<=-2 and a.slot=="b","last gnoll: critical available blink instead of fatal walking")
check(p.blink_escape(blinkstate).x<=-2,"blink advances distance outside reach")
blinkstate.blink_grid=function() return {walk=true,occupied=true} end
check(p.blink_escape(blinkstate)==nil,"never blink to occupied tile")
blinkstate.blink_grid=function(x,y) return {walk=x<=-2} end
blinkstate.mesmerised=true
check(p.blink_escape(blinkstate)==nil,"no illegal blink away while mesmerised")
blinkstate.mesmerised=false;blinkstate.anchored=true
check(p.blink_escape(blinkstate)==nil,"no blink while dimensionally anchored")
blinkstate.anchored=false;blinkstate.here={up=true}
check(p.decide(blinkstate).kind=="up","immediate stair saves scarce blink")
local mstate=state{hp=15,max_hp=30,mesmerised=true,enemies={maggie,enemy},can_read=true,ranged=true}
a,choices=p.decide(mstate)
check(a.kind=="attack" and a.x==maggie.x and not choices[1] and not choices[10],"Maggie: prioritize mesmeriser, no illegal escape")
mstate.cancel="c"
check(p.decide(mstate).slot=="c","cancellation breaks mesmerisation")
mstate.cancel=nil;mstate.teleport="t"
a,choices=p.decide(mstate)
check(a.slot=="t" and choices[11] and not choices[1],"teleport offered while mesmerised")
mstate.anchored=true
a,choices=p.decide(mstate)
check(a.kind=="attack" and not choices[11],"no teleport while anchored")
local fresh=state{hp=30,max_hp=30,ranged=true,enemies={maggie},can_read=true}
a,choices=p.decide(fresh)
check(a.kind=="attack" and choices[1] and choices[18],"strong opponent: consult before HP loss")
fresh.enemies={polearm,{x=3,y=0,name="gnoll",threat=2,reach=2,attackable=true}}
a,choices=p.decide(fresh)
check(choices and choices[1],"gnoll group: earlier checked retreat offered")
fresh.turn=20;local prior=p.advice_state(fresh)
fresh.turn=21;fresh.mesmerised=true
check(p.advice_due(p.advice_state(fresh),prior)=="worsening","new disabling status forces immediate review")
check(p.discovery_allowed(state{prep_discovery=true,can_read=true}),"early safe duplicate scroll discovery when no rescue supplies known")
check(not p.discovery_allowed(state{prep_discovery=true,can_read=true,poisoned=true}),"no early scroll experiments while poisoned")
local poison=state{hp=6,max_hp=30,poisoned=true,poison_survival=-5,panic_potion="j",enemies={polearm}}
check(p.decide(poison).kind=="desperate_quaff","lethal poison last resort with no known cure")
poison.cure="c";check(p.decide(poison).slot=="c","known cure before gamble")
poison.cure=nil;poison.poison_survival=3
check(p.decide(poison).kind=="desperate_quaff","critical forecast: act before the last HP")
poison.hp=15;poison.poison_survival=8
check(p.decide(poison).kind~="desperate_quaff","no gamble while forecast remains survivable")
fresh.mesmerised=false;fresh.enemies={{x=6,y=0,name="Maggie",threat=3,range=7,mesmeriser=true,attackable=true}}
a,choices=p.decide(fresh)
check(choices and choices[1] and choices[18],"Maggie review even at ranged spell distance")
print("PASS "..count.." independent policy assertions")

-- 20:11 Ijyb: don't begin multi-turn native rest as soon as a dangerous
-- attacker disappears while we are still badly hurt.
local ijyb=state{level="D:3",turn=1675,hp=10,max_hp=30,enemies={{name="Ijyb",x=0,y=-4,threat=2,range=7}}}
local contact=p.contact_window(nil,ijyb)
check(contact and contact.until_turn==1683,"remember dangerous recent hostile")
ijyb.turn=1678;ijyb.enemies={};ijyb.recent_contact=p.contact_window(contact,ijyb)~=nil
check(p.decide(ijyb).kind=="move","Ijyb: complete retreat while out of sight")
ijyb.may_ascend=false
check(p.decide(ijyb).kind=="wait","no staircase: single recheck instead of native rest")
ijyb.confirmed_kill="Ijyb"
check(p.contact_window(contact,ijyb)==nil,"confirmed kill releases contact memory")
ijyb.confirmed_kill=nil
ijyb.turn=1683;ijyb.recent_contact=p.contact_window(contact,ijyb)~=nil
check(p.decide(ijyb).kind=="rest","bounded recent-contact memory")
local hornet={name="hornet",x=1,y=3,threat=3,pace=1.5,attackable=true,wands={[35]=4,[36]=9,[37]=8}}
local h=state{hp=67,max_hp=67,ranged=true,enemies={hornet},grid=far_stair,can_read=true}
a=p.decide(h)
check(a.kind=="wand" and a.wand_id==36 and a.slot==9,"hornet: use immobilising wand before it reaches melee")
h.enemies[1].wands={[35]=4}
a=p.decide(h)
check(a.kind=="wand" and a.wand_id==35,"hornet: available acid instead of ineffective bow")
h.enemies={{name="Terence",x=2,y=0,threat=2,attackable=true,wounds=2,wands={[16]=6}}}
h.stalled_shots=3
a=p.decide(h)
check(a.kind=="wand" and a.wand_id==16,"switch after three shots without visible progress")
h.confused=true
check(p.decide(h).kind~="wand","no wand while confused")
h.confused=false;h.stalled_shots=0;h.enemies[1].wands={}
check(p.decide(h).kind=="attack","unchanged normal combat when no wand needed")
print("PASS "..count.." total policy assertions")

local wight={x=1,y=0,threat=2,attackable=true,fearable=false}
local natural={x=1,y=0,threat=2,attackable=true,fearable=true}
check(not p.fear_useful(state{enemies={wight}}),"undead fear immunity")
check(p.fear_useful(state{enemies={natural}}),"checked susceptible fear")
check(not p.fear_useful(state{enemies={wight,natural}}),"do not rely on fear with immune adjacent threat")
local shot=state{ranged=true,enemies={{x=3,y=0,threat=1,shot_blocked=true}},fire_from=function(x,y) return x==0 and y==1 end}
local sidestep=p.reposition(shot)
check(sidestep and sidestep.dy==1 and p.action_id(shot,sidestep)==45,"only verified clear shot sidestep")
shot.fire_from=function()return false end
check(not p.reposition(shot),"no blind sidestep")
check(p.decide(state{hp=15,poisoned=true,poison_survival=8,cure="c",caught=true}).slot=="c","serious poison before struggle")
check(p.potion_discovery_allowed(state{explored=true,exploration_result="complete",can_read=true}),"safe duplicate potion discovery")
check(not p.potion_discovery_allowed(state{explored=true,exploration_result="complete",can_read=true,recent_contact=true}),"no potion experiment during recent contact")
print("PASS "..count.." policy assertions including survival regressions")

-- Real D:2 regression: eight weak distant enemies, full HP, a repeated
-- stair retreat. The cycle edge must not become the next chosen step.
local loop=state{hp=37,max_hp=37,safe=false,ranged=true,retreat_loop=true,qwen_retreat=true,
    enemies={{x=-7,y=1,threat=0,attackable=true},{x=-6,y=2,threat=1,attackable=true}}}
loop.retreat_edge_ok=function(x,y,a,b) return p.edge_key(x,y,a,b)~=p.edge_key(0,0,-1,0) end
check(p.decide(loop).kind=="attack","healthy weak encounter breaks retreat loop by fighting")
loop.enemies={{x=4,y=0,threat=3,attackable=false}}
loop.hp=10;loop.heal="h"
check(p.decide(loop).slot=="h","loop recovery cannot override emergency healing")
loop.hp=20;loop.heal=nil
loop.grid=function(x,y)
    if math.abs(x)<=4 and math.abs(y)<=4 then return {walk=true,up=x==-3 and y==0} end
end
a=p.decide(loop)
check(a.kind=="move" and loop.retreat_edge_ok(0,0,a.dx,a.dy),"combat retreat actually skips banned loop edge")
loop.may_ascend=false
loop.grid=function(x,y) if x==0 and y==0 or x==-1 and y==0 or x==0 and y==1 then return {walk=true} end end
loop.enemies={{x=5,y=0,threat=1,attackable=false}}
a=p.fallback(loop)
check(a.kind=="move" and a.dx==0 and a.dy==1,"fallback prefers comparable non-cycle tile")
loop.grid=function(x,y) if y==0 and (x==0 or x==-1) then return {walk=true} end end
check(p.fallback(loop).kind=="move","only legal escape still usable in extremis")
loop.here={up=true};loop.may_ascend=true
check(p.decide(loop).kind=="up","actual staircase remains permitted")
print("PASS "..count.." policy assertions including combat retreat loop")

-- New Year's Eve: Robin's individually harmless goblins can overwhelm a
-- low-level hunter. Strong ranged disabling foes need cover before HP falls.
local pack=state{xl=4,turn=100,level="D:2",hp=37,max_hp=37,ranged=true,safe=false,
  enemies={{x=4,y=1,threat=0,attackable=true},{x=5,y=0,threat=0},
    {x=4,y=-1,threat=0},{x=6,y=1,threat=1},{x=5,y=-2,threat=0}}}
a,choices=p.decide(pack)
check(choices and choices[1] and choices[18],"weak early pack receives alternatives while health full")
local prev=p.advice_state(pack)
pack.turn=101;pack.enemies[1].x=2;pack.enemies[2].x=2;pack.enemies[3].x=3
check(p.advice_due(p.advice_state(pack),prev)=="encounter","pack convergence bypasses advice cooldown")
a,choices=p.decide(pack)
check(a.kind=="move" and a.dx<0 and choices[1],"retreat before low-threat pack surrounds hunter")
pack.xl=12
check(p.decide(pack).kind=="attack","late-game weak group is not automatically fled")
pack.xl=4;pack.enemies[1].restrained=true;pack.enemies[2].restrained=true
check(not select(2,p.pack_pressure(pack)),"restrained enemies do not trigger immediate pack pressure")
local grinder={name="Grinder",x=1,y=-4,threat=3,range=7,reach=1,pace=1,attackable=true}
local fogstate=state{xl=3,turn=1833,level="D:3",hp=30,max_hp=30,ranged=true,safe=false,can_read=true,
  enemies={grinder},fog="f",grid=far_stair}
a,choices=p.decide(fogstate)
check(choices and choices[1] and choices[44],"early ranged disable danger exposes checked fog option")
fogstate.qwen_retreat=true
check(p.decide(fogstate).slot=="f","honor retreat by screening ranged threat before melee or paralysis")
fogstate.here={up=true}
check(p.decide(fogstate).kind=="up","actual staircase still takes priority over fog")
fogstate.here={};fogstate.can_read=false
check(p.decide(fogstate).kind~="read","no illegal fog when unable to read")
local priest={name="orc priest",x=2,y=0,threat=2,range=8,reach=2,pace=1,attackable=true}
local losstate=state{hp=30,max_hp=37,safe=false,ranged=true,enemies={priest},grid=far_stair,hp_loss=7,
  cover_from=function(x,y,m) return x>=0 end}
a=p.decide(losstate)
check(a.kind=="move" and a.dx<0,"break spell LOS instead of standing against projected long pursuit")
local function same(a,b) return a.kind==b.kind and a.x==b.x and a.y==b.y and a.slot==b.slot and a.dx==b.dx and a.dy==b.dy end
local shot={kind="attack",x=1,y=0}
local retreat={kind="move",reason="upstairs",dx=-1,dy=0}
local ids,offered=p.learning_choices(state{ranged=true},shot,{[18]=shot,[1]=retreat},{1,18},same)
check(#ids==3 and offered[18]==shot and offered[1]==retreat,"cooldown telemetry keeps real checked alternatives")
ids,offered=p.learning_choices(state{ranged=true},{kind="attack",x=2,y=0},{[18]=shot,[1]=retreat},{1,18},same)
check(#ids==2 and offered[1]==nil,"changed action cannot inherit stale alternatives")
ids,offered=p.learning_choices(state{ranged=true},shot,nil,{1,18},same)
check(#ids==2 and offered[18]==shot,"hard Lua action records only that action")
print("PASS "..count.." policy assertions including pack, ranged cover, learning telemetry")
-- New-year observed centaur, ogre, navigation and equipment regressions.
local centaur={name="centaur",x=4,y=0,range=7,reach=1,pace=1.5,threat=2,attackable=true,wands={[36]="a",[17]="b"}}
local exposed=state{hp=20,max_hp=30,can_read=true,safe=false,ranged=true,enemies={centaur},blink="z",blink_range=4,
    blink_grid=function(x,y) return {walk=x==-2} end,blink_los=function() return true end}
check(not p.blink_escape(exposed),"do not burn blink in unchanged centaur firing lane")
exposed.blink_los=function(x,y) return x>=-1 end
check(p.blink_escape(exposed).x<=-2,"real cover is a useful blink")
local _,wand=p.wand_actions(exposed,centaur)
check(wand.wand_id==17,"disable ranged shooter rather than merely root")
exposed.blink=nil;exposed.fog="f";exposed.hp=30
check(p.decide(exposed).slot=="f","early fog against fast ranged pressure")
local ogre={name="ogre",x=1,y=0,range=1,reach=1,pace=1,threat=2,attackable=true,wands={[16]="l"}}
local burststate=state{safe=false,ranged=true,can_read=true,enemies={ogre},grid=function(x,y) return {walk=math.abs(x)<=3 and math.abs(y)<=3} end}
check(p.decide(burststate).kind=="wand","use combat resource before ogre burst")
local recovery={shape="known",history={},avoid={edge=true},until_turn=100}
for i=1,8 do p.note_mixed_navigation(recovery,{shape="known",x=i,y=1},i,{kind="move"},true) end
check(not recovery.until_turn and not next(recovery.avoid),"resume native exploration after proven recovery")
local repeating={shape="known",history={},avoid={edge=true},until_turn=100}
for i=1,12 do p.note_mixed_navigation(repeating,{shape="known",x=(i%2),y=1},i,{kind="move"},true) end
check(repeating.until_turn and next(repeating.avoid),"repeated cells cannot clear detour")
check(p.ring_score("ring of slaying",5)>p.ring_score("ring of intelligence",5),"hunter ring scoring")
local _,protected=p.ring_score("ring of poison resistance",0)
check(protected,"protect a unique defensive resistance")
check(p.armour_upgrade({name="+2 ring mail",ac=5,plus=2,encumbrance=7},{name="+0 leather armour",ac=3,plus=0,encumbrance=4}),"ordinary armour material improvement")
check(not p.armour_upgrade({name="+3 ring mail",ac=5,plus=3,encumbrance=7},{name="+0 leather armour of fire resistance",ac=3,plus=0,encumbrance=4,branded=true}),"preserve known armour resistance")
print("PASS "..count.." policy assertions including new year regressions")
