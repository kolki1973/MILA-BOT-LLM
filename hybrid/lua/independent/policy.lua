-- Independently designed decision policy. Only consumes observed game state.
-- No Crawl APIs or global state: deterministic, testable and side-effect free.
local P = {}
local steps = {{0,-1},{1,0},{0,1},{-1,0},{1,-1},{1,1},{-1,1},{-1,-1}}
P.steps = steps
local function dist(x,y,a,b) return math.max(math.abs(x-a),math.abs(y-b)) end
P.distance = dist
local function key(x,y) return x..":"..y end

-- Breadth-first search in a known, traversable graph. Return one next step.
-- Risk on the first step may be constrained by the caller.
local function target_path(grid,goal,first_ok,limit,edge_ok,budget,hint)
    local q,seen={},{}
    local function priority(n) return n.d+2*n.h end
    local function earlier(a,b)
        local ac,bc=priority(a),priority(b)
        return ac<bc or ac==bc and a.h<b.h
    end
    local function push(n)
        local i=#q+1
        while i>1 do
            local parent=math.floor(i/2)
            if not earlier(n,q[parent]) then break end
            q[i]=q[parent];i=parent
        end
        q[i]=n
    end
    local function pop()
        local head,last=q[1],table.remove(q)
        if #q>0 then
            local i=1
            while i*2<=#q do
                local child=i*2
                if child+1<=#q and earlier(q[child+1],q[child]) then child=child+1 end
                if not earlier(q[child],last) then break end
                q[i]=q[child];i=child
            end
            q[i]=last
        end
        return head
    end
    local initial=hint(0,0)
    push({x=0,y=0,d=0,h=initial});seen[0]=0
    local best,best_hint=nil,initial
    local maxnodes=math.min(limit or 900,budget and budget.left or 900)
    for _=1,maxnodes do
        if #q==0 then return end
        local n=pop()
        if budget then budget.left=budget.left-1 end
        local k=n.x*512+n.y
        if seen[k]==n.d then
            local c=grid(n.x,n.y)
            if c and goal(c,n.x,n.y) then return n end
            if n.d>0 and n.h<best_hint then best,best_hint=n,n.h end
            for _,step in ipairs(steps) do
                local x,y=n.x+step[1],n.y+step[2]
                local key=x*512+y
                local d=n.d+1
                if (seen[key]==nil or d<seen[key]) and (not edge_ok or edge_ok(n.x,n.y,x,y)) then
                    local v=grid(x,y)
                    if v and v.walk and not v.occupied then
                        if n.d>0 or not first_ok or first_ok(x,y) then
                            seen[key]=d
                            push({x=x,y=y,d=d,h=hint(x,y),dx=n.dx or step[1],dy=n.dy or step[2]})
                        end
                    else seen[key]=-1 end
                end
            end
        end
    end
    if #q>0 and best then best.partial=true;return best end
end

function P.goal_hint(goals)
    if not goals or #goals==0 then return end
    return function(x,y)
        local nearest=math.huge
        for _,p in ipairs(goals) do nearest=math.min(nearest,dist(x,y,p.x,p.y)) end
        return nearest
    end
end

function P.path(grid, goal, first_ok, limit, edge_ok, budget, hint)
    if hint then return target_path(grid,goal,first_ok,limit,edge_ok,budget,hint) end
    -- Bounded across ALL searches in one ready() call. The native VM
    -- disables ready() entirely if an exhaustive search exceeds its quota.
    -- Integer keys avoid repeated coordinate-string allocations in the hot loop.
    local q,seen={{x=0,y=0,d=0}},{[0]=true}
    local at=1
    local maxnodes=math.min(limit or 900,budget and budget.left or 900)
    while at<=#q and at<=maxnodes do
        local n=q[at]; at=at+1
        if budget then budget.left=budget.left-1 end
        local c=grid(n.x,n.y)
        if c and goal(c,n.x,n.y) then return n end
        for _,d in ipairs(steps) do
            local x,y=n.x+d[1],n.y+d[2]
            local k=x*512+y
            if not seen[k] and (not edge_ok or edge_ok(n.x,n.y,x,y)) then
                local v=grid(x,y)
                if v and v.walk and not v.occupied
                    and (n.d>0 or not first_ok or first_ok(x,y)) then
                    seen[k]=true
                    q[#q+1]={x=x,y=y,d=n.d+1,dx=n.dx or d[1],dy=n.dy or d[2]}
                elseif not v or not v.walk or v.occupied then seen[k]=true end
            end
        end
    end
    -- A depleted queue proves disconnection in the currently known graph.
    -- A depleted node budget does not: never infer a sealed room from it.
    return nil, at>#q and "unreachable" or "budget"
end

-- A remembered stationary obstacle remains an obstacle outside LOS. The
-- native map already knows about these; never treat an unseen mobile foe as
-- permanently blocking the corridor.
function P.remembered_obstacle(cell)
    return not cell.visible and cell.monster and cell.monster:is_stationary() or false
end

-- Undirected edges in the current navigation coordinate frame.
function P.edge_key(x,y,a,b)
    local lhs,rhs=key(x,y),key(a,b)
    if lhs>rhs then lhs,rhs=rhs,lhs end
    return lhs.."|"..rhs
end

-- Compile the handful of blocked edges once, rather than allocate several
-- strings for every BFS neighbour. Lua's native execution quota matters on
-- large floors, especially when an alternative route is unreachable.
function P.edge_filter(avoid,ox,oy)
    local blocks={}
    for edge in pairs(avoid) do
        local x,y,a,b=edge:match("^(-?%d+):(-?%d+)|(-?%d+):(-?%d+)$")
        if x then
            local lhs=(tonumber(x)-ox)*512+tonumber(y)-oy
            local rhs=(tonumber(a)-ox)*512+tonumber(b)-oy
            blocks[lhs]=blocks[lhs] or {};blocks[lhs][rhs]=true
            blocks[rhs]=blocks[rhs] or {};blocks[rhs][lhs]=true
        end
    end
    return function(x,y,a,b)
        local row=blocks[x*512+y]
        return not row or not row[a*512+b]
    end
end

-- Detect two complete repeats, including the closing position. A single
-- backtrack, a stationary turn, or a one-off visit is not a loop.
function P.navigation_loop(history)
    local n=#history
    for period=2,8 do
        if n>=2*period+1 then
            local same=true
            for i=n-period,n do
                local a,b=history[i],history[i-period]
                if a.x~=b.x or a.y~=b.y then same=false;break end
            end
            if same then
                local edges={}
                for i=n-period,n-1 do
                    local a,b=history[i],history[i+1]
                    if a.x~=b.x or a.y~=b.y then edges[P.edge_key(a.x,a.y,b.x,b.y)]=true end
                end
                if next(edges) then return edges,period end
            end
        end
    end
end

-- Only called for safe, peaceful navigation. Old saves have visits but no
-- dedicated motion history; migrate the distinct positions once.
function P.note_navigation(nav,turn)
    local migrated=not nav.motion
    if migrated then
        nav.motion={}
        for _,v in ipairs(nav.visits or {}) do
            local last=nav.motion[#nav.motion]
            if not last or last.x~=v.x or last.y~=v.y then nav.motion[#nav.motion+1]={x=v.x,y=v.y} end
        end
    end
    nav.avoid=nav.avoid or {}
    for edge,until_turn in pairs(nav.avoid) do
        if until_turn<=turn then nav.avoid[edge]=nil end
    end
    local last=nav.motion[#nav.motion]
    local moved=not last or last.x~=nav.x or last.y~=nav.y
    if moved then nav.motion[#nav.motion+1]={x=nav.x,y=nav.y} end
    while #nav.motion>24 do table.remove(nav.motion,1) end
    if not moved and not migrated then return end
    local edges,period=P.navigation_loop(nav.motion)
    -- Clear an emergency detour once eight distinct peaceful steps prove
    -- progress; a repeated position resets the streak.
    if next(nav.avoid) and moved then
        local key=nav.x..","..nav.y
        nav.recovery=nav.recovery or {}
        if nav.recovery[key] then nav.recovery={} end
        nav.recovery[key]=true
        local count=0;for _ in pairs(nav.recovery) do count=count+1 end
        if count>=8 and not edges then nav.avoid={};nav.recovery=nil end
    else nav.recovery=nil end
    if edges then
        for edge in pairs(edges) do nav.avoid[edge]=turn+80 end
        nav.motion={{x=nav.x,y=nav.y}};nav.recovery=nil
        return period
    end
end

-- Crawl checks whether a monster can reach the player even when visible
-- through transparent terrain. Require BOTH native safety signals, no
-- unobstructed line of sight, separation and no recent HP loss. A merely
-- unattackable enemy in an open corridor remains a threat.
function P.contained_enemy(native_safe,monster_safe,clear_los,distance,hp_loss)
    return native_safe and monster_safe and not clear_los and distance>1 and (hp_loss or 0)==0
end

-- A second history survives native autoexplore and combat-mode switches.
-- Coordinates are relative to the bounds of the known map, not to the last
-- manual step. New map knowledge invalidates the sampled frame, which is
-- useful progress in itself. No hidden game state or native exclusions.
function P.map_frame(map)
    local minx,miny,maxx,maxy,n=math.huge,math.huge,-math.huge,-math.huge,0
    for _,c in pairs(map) do
        minx=math.min(minx,c.x);miny=math.min(miny,c.y)
        maxx=math.max(maxx,c.x);maxy=math.max(maxy,c.y);n=n+1
    end
    if n==0 then return end
    return {x=-minx,y=-miny,shape=n..":"..(maxx-minx)..":"..(maxy-miny)}
end

function P.note_mixed_navigation(state,frame,turn,previous,peaceful)
    if not frame or state.turn==turn then return end
    state.turn=turn
    if state.shape~=frame.shape then
        state.shape=frame.shape;state.history={};state.avoid={};state.until_turn=nil;state.retreat=nil;state.recovery=nil
    end
    if state.until_turn and turn>=state.until_turn then state.avoid={};state.until_turn=nil;state.retreat=nil;state.recovery=nil end
    state.history=state.history or {};state.avoid=state.avoid or {}
    local moving=previous and (previous.kind=="move" or previous.kind=="explore")
    if not moving then state.history={} end
    local history=state.history
    local last=history[#history]
    if last and last.x==frame.x and last.y==frame.y then return end
    local retreat=previous and previous.kind=="move" and (previous.reason=="upstairs" or previous.reason=="separation" or previous.reason=="autonomous fallback" or previous.reason=="committed retreat")
    history[#history+1]={x=frame.x,y=frame.y,kind=previous and previous.kind,retreat=not not retreat}
    while #history>24 do table.remove(history,1) end
    local edges,period=P.navigation_loop(history)
    if state.until_turn and peaceful and moving then
        local key=frame.x..","..frame.y
        state.recovery=state.recovery or {}
        if state.recovery[key] then state.recovery={} end
        state.recovery[key]=true
        local count=0;for _ in pairs(state.recovery) do count=count+1 end
        if count>=8 and not edges then
            state.avoid={};state.until_turn=nil;state.retreat=nil;state.recovery=nil
        end
    else state.recovery=nil end
    if not edges then return end
    local explore,move,escaping=false,false,false
    for i=#history-period+1,#history do
        explore=explore or history[i].kind=="explore"
        move=move or history[i].kind=="move"
        escaping=escaping or history[i].retreat
    end
    -- Pure peaceful cycles are already handled by note_navigation. Detect
    -- mixed native exploration/manual movement (and pure tactical cycles).
    if not (explore and move or escaping) then return end
    for edge in pairs(edges) do state.avoid[edge]=true end
    state.until_turn=turn+80;state.retreat=escaping or state.retreat
    state.history={{x=frame.x,y=frame.y}};state.recovery=nil
    return period
end

-- Prefer a complete route that avoids the loop, not merely a different
-- initial keypress. If none exists, still allow a new first step (the old
-- edge may be a necessary bridge later). Combat uses a separate filter.
function P.navigation_path(s,goal,limit,hint)
    if not s.nav_edge_ok then return P.path(s.grid,goal,nil,limit,nil,s.path_budget,hint) end
    local strict=P.path(s.grid,goal,nil,limit,s.nav_edge_ok,s.path_budget,hint)
    if strict then return strict end
    return P.path(s.grid,goal,function(x,y) return s.nav_edge_ok(0,0,x,y) end,limit,nil,s.path_budget,hint)
end

-- Deliberately simple estimate of base damage per delay with a small
-- known-brand allowance. Not a complete Crawl damage simulator.
function P.ranged_score(damage,delay,plus,branded)
    return math.max(0,damage+(plus or 0))*10/math.max(1,delay)*(branded and 1.15 or 1)
end
function P.armour_score(ac,encumbrance,plus)
    return ac+(plus or 0)-math.max(0,encumbrance)*.45
end

-- Known ordinary rings only. Keep unique defensive resistances; replace
-- a temporary see-invisible ring only after the contact window is over.
function P.ring_score(name,plus)
    local n=(name or ""):lower()
    if n:find("ring of protection",1,true) and not n:find("from",1,true) then return (plus or 0)*1.1,false end
    if n:find("ring of evasion",1,true) then return (plus or 0)*1.2,false end
    if n:find("ring of slaying",1,true) then return (plus or 0)*1.4,false end
    if n:find("ring of dexterity",1,true) then return (plus or 0)*.8,false end
    if n:find("ring of strength",1,true) then return (plus or 0)*.25,false end
    if n:find("ring of intelligence",1,true) then return (plus or 0)*.1,false end
    if n:find("ring of see invisible",1,true) then return 1.5,false end
    if n:find("ring of magical power",1,true) or n:find("ring of wizardry",1,true) then return 0,false end
    if n:find("ring of poison resistance",1,true) or n:find("ring of willpower",1,true)
        or n:find("ring of protection from",1,true) or n:find("ring of resist corrosion",1,true) then return 3,true end
end
function P.armour_upgrade(new,old)
    if not new or not old or new.artefact or old.artefact then return false end
    if type(new.ac)~="number" or type(old.ac)~="number" or type(new.plus)~="number" or type(old.plus)~="number" then return false end
    -- Never exchange a known branded/ego protection for an unbranded
    -- item or a different ego; compare different ordinary base armours.
    if old.branded and old.name:gsub("^[+-]%d+ ","")~=new.name:gsub("^[+-]%d+ ","") then return false end
    return P.armour_score(new.ac,new.encumbrance or 0,new.plus)>P.armour_score(old.ac,old.encumbrance or 0,old.plus)+.9
end

-- Public monster descriptions report base travel speed; status effects
-- and the player's current movement cost change the pursuit estimate.
function P.pace(description,status,movement_cost)
    local d=(description or ""):lower()
    local st=(status or ""):lower()
    local percent=tonumber(d:match("travel:%s*(%d+)%%")) or tonumber(d:match("speed:%s*(%d+)%%"))
    if not percent then
        percent=d:find("extremely fast",1,true) and 200 or d:find("very fast",1,true) and 150
            or d:find("fast",1,true) and 120 or d:find("very slow",1,true) and 50
            or d:find("slow",1,true) and 80 or 100
    end
    local ratio=percent/100*(movement_cost or 10)/10
    if st:find("fast",1,true) or st:find("berserk",1,true) then ratio=ratio*1.5 end
    if st:find("slow",1,true) then ratio=ratio*2/3 end
    return ratio
end

function P.risk(s,x,y)
    local risk=0
    for _,m in ipairs(s.enemies) do
        local d=dist(x,y,m.x,m.y)
        local weight=1+(m.threat or 1)
        if d<=1 then risk=risk+12*weight
        elseif d<=math.max(2,m.reach or 1) then risk=risk+4*weight
        else risk=risk+weight/d end
        if m.petrify and d<=4 then risk=risk+8 end
        if (m.range or 1)>math.max(2,m.reach or 1) and d<=(m.range or 1)
            and s.cover_from and s.cover_from(x,y,m) then risk=risk+3*weight end
    end
    return risk
end

local function action(kind, fields)
    fields=fields or {}; fields.kind=kind; return fields
end
local function viable(s,x,y)
    local c=s.grid(x,y)
    return c and c.walk and not c.occupied and not c.invisible
end
local function escape(s)
    if s.immobile or s.confused or s.mesmerised then return end
    if s.here.up and s.may_ascend then return action("up") end
    local old=P.risk(s,0,0)
    local path
    if s.may_ascend then
        local goals=s.upstairs_targets and s.upstairs_targets()
        if not goals or #goals>0 then
            path=P.path(s.grid,function(c) return c.up end,function(x,y)
                return viable(s,x,y) and P.risk(s,x,y)<=old+0.001
            end,nil,s.retreat_edge_ok,s.path_budget,P.goal_hint(goals))
        end
    end
    if path and path.d>0 then
        -- A partial A* route has no confirmed full stair distance. It can
        -- progress toward a known stair but must not be called a short escape.
        return action("move",{dx=path.dx,dy=path.dy,reason="upstairs",distance=not path.partial and path.d or nil})
    end
    local best,score
    for _,d in ipairs(steps) do
        local x,y=d[1],d[2]
        if viable(s,x,y) and (not s.retreat_edge_ok or s.retreat_edge_ok(0,0,x,y)) then
            local r=P.risk(s,x,y)
            if r<old-0.01 and (not score or r<score) then
                best,score=action("move",{dx=x,dy=y,reason="separation",distance=1}),r
            end
        end
    end
    return best
end

-- A ranged attack can have clear LOS but an obstructed projectile path.
-- Look for a single verified sidestep; never deliberately shoot allies.
function P.reposition(s)
    if not s.ranged or not s.fire_from or s.immobile or s.confused or s.mesmerised then return end
    local old=P.risk(s,0,0)
    local best,score
    for _,step in ipairs(steps) do
        local x,y=step[1],step[2]
        if viable(s,x,y) and (not s.retreat_edge_ok or s.retreat_edge_ok(0,0,x,y)) then
            local risk=P.risk(s,x,y)
            if risk<=old+.01 then
                for _,m in ipairs(s.enemies) do
                    if m.shot_blocked and s.fire_from(x,y,m) then
                        local rank=risk+(s.visits and math.min(8,s.visits(x,y))*.25 or 0)
                            - (m.threat or 0)*.20
                        if not score or rank<score then score=rank;best=action("move",{dx=x,dy=y,reason="clear blocked shot",navigation=true}) end
                    end
                end
            end
        end
    end
    return best
end

-- Don't spend a Fear scroll if all meaningful pursuers are immune or
-- already afraid. Fearability is a conservative public-API observation.
function P.fear_useful(s)
    local affected,dangerous_immune=0,0
    for _,m in ipairs(s.enemies) do
        local d=dist(0,0,m.x,m.y)
        if m.fearable then
            affected=affected+1
        elseif d<=math.max(2,m.reach or 1) and ((m.threat or 0)>=1 or not m.restrained) then
            dangerous_immune=dangerous_immune+1
        end
    end
    return affected>0 and (dangerous_immune==0 or affected>=2 and affected>dangerous_immune)
end
function P.fog_useful(s)
    for _,m in ipairs(s.enemies) do
        local d=dist(0,0,m.x,m.y)
        if d>=2 and d<=(m.range or 1) and (m.range or 1)>math.max(2,m.reach or 1) then return true end
    end
    return false
end

-- Checked controlled blink: require a real improvement in separation or
-- cover, and never land within any visible hostile's melee/reach range.
-- The adapter checks LOS, occupancy, terrain and withheld cells.
function P.blink_escape(s)
    if not s.blink or not s.blink_grid or not s.blink_range or s.mesmerised
        or s.anchored or s.afraid or s.immobile or s.confused or s.petrifying
        or not s.can_read or #s.enemies==0 then return end
    local old,old_exposure=math.huge,0
    for _,m in ipairs(s.enemies) do
        local d=dist(0,0,m.x,m.y)
        old=math.min(old,d)
        if (m.range or 1)>(m.reach or 1) and d<=(m.range or 1)
            and (not s.blink_los or s.blink_los(0,0,m)) then
            old_exposure=old_exposure+1+(m.threat or 1)
        end
    end
    local best,score
    for y=-s.blink_range,s.blink_range do
        for x=-s.blink_range,s.blink_range do
            local jump=dist(0,0,x,y)
            if jump>=2 then
                local nearest,exposure,legal=math.huge,0,true
                for _,m in ipairs(s.enemies) do
                    local d=dist(x,y,m.x,m.y)
                    nearest=math.min(nearest,d)
                    if d<=math.max(1,m.reach or 1) then legal=false;break end
                end
                if legal then
                    local cell=s.blink_grid(x,y)
                    if cell and cell.walk and not cell.occupied and not cell.invisible then
                        for _,m in ipairs(s.enemies) do
                            if dist(x,y,m.x,m.y)<=(m.range or 1)
                                and (not s.blink_los or s.blink_los(x,y,m)) then
                                exposure=exposure+1+(m.threat or 1)
                            end
                        end
                        local separation=nearest>=math.max(3,old+1)
                        local cover=old_exposure>0 and exposure<old_exposure
                        -- Jumping further in the same exposed firing lane is
                        -- not escape. Exception: a checked usable upstairs.
                        local improvement=(cell.up and s.may_ascend) or cover
                            or separation and (old_exposure==0 and exposure==0)
                        local value=nearest*6-exposure*15+(cell.up and 25 or 0)+jump*.2-P.risk(s,x,y)
                        if improvement and (not score or value>score) then
                            best,score=action("blink",{slot=s.blink,x=x,y=y,reason="checked escape landing"}),value
                        end
                    end
                end
            end
        end
    end
    return best
end

-- Wait one turn behind a friendly butterfly screen. Normally require
-- enemies outside attack range; narrowly allow distant weak foes at high HP.
local function screen_wait(s,limit,normal)
    if #s.enemies==0 or s.invisible or s.confused or s.petrifying
        or s.poisoned or s.immobile or (s.butterfly_screen or 0)==0
        or (s.screen_waits or 0)>=limit then return end
    local pressure=false
    for _,m in ipairs(s.enemies) do
        local d=dist(0,0,m.x,m.y)
        if not m.range or m.petrify or d<=1 then return end
        if d<=m.range then
            -- A weak distant foe may enter sight while butterflies expire.
            -- At near-full HP, permit a short, monitored wait when no
            -- checked attack or escape is possible; never in an emergency.
            if not normal or not m.threat or m.threat>1
                or s.hp/s.max_hp<.90 or (s.hp_loss or 0)>0
                or #s.enemies>2 or (s.screen_waits or 0)>=8 then return end
            pressure=true
        end
    end
    return action("wait",{reason=pressure and "brief wait with distant weak foe" or "one turn behind butterfly screen"})
end

-- Accept only Crawl's explicit terminal exploration messages.
function P.exploration_result(messages)
    local m=messages:lower()
    if m:find("done exploring",1,true) then return "complete" end
    local partial=m:find("partly explored",1,true)
    local blocked=m:find("could not explore",1,true)
    if partial or blocked then
        -- Native Crawl uses both terminal phrasings. Treat a confirmed
        -- optional barrier as completion of the safe portion, not a failed
        -- action to retry. An ordinary unopened door is never optional.
        if m:find("unopened door",1,true) then return end
        if m:find("unvisited transporter",1,true) then return "partial-transporter" end
        if m:find("unopened runed door",1,true) then return "partial-runed-door" end
        if partial and m:find("can't reach",1,true) then return "partial" end
    end
end

local supplies={
    {28,"scroll of blinking",2}, {29,"scroll of teleportation",3},
    {30,"potion of heal wounds",3}, {31,"potion of curing",5},
    {32,"scroll of fear",2}, {33,"scroll of identify",3},
    {34,"scroll of enchant weapon",2}
}
-- 0.35 opens shops sorted by item type, not the public stock array.
-- The first slash sorts by price. A unique price gives a verifiable
-- menu letter regardless of the ordering of cheaper equal-price items.
function P.price_slot(stock,price)
    local lower,equal=0,0
    for _,it in ipairs(stock) do
        if it.price<price then lower=lower+1
        elseif it.price==price then equal=equal+1 end
    end
    if equal==1 and lower<26 then return string.char(97+lower) end
end
function P.shop_choices(stock,owned,gold)
    local choices,ids={},{}
    for _,rule in ipairs(supplies) do
        local id,name,cap=rule[1],rule[2],rule[3]
        if (owned[name] or 0)<cap then
            for _,item in ipairs(stock) do
                if item.name:lower():gsub("scrolls of","scroll of"):gsub("potions of","potion of"):find(name,1,true) and item.price>0 and item.price<=gold
                    and not item.listed and (not choices[id] or item.price<choices[id].price) then
                    choices[id]=action("buy",{id=id,slot=item.slot,name=item.name,price=item.price,owned=owned[name] or 0})
                end
            end
        end
        if choices[id] then ids[#ids+1]=id end
    end
    return choices[ids[1]],choices,ids
end

-- Read-identify duplicate scrolls after exploration, or earlier when
-- no known rescue supplies exist. Only in a healthy, safe situation.
-- Reading can have side effects. Duplicate potions are tried separately
-- only in settled, safe conditions; retain at least one of the tested stack.
function P.discovery_allowed(s)
    return (s.explored and s.exploration_result=="complete" or s.prep_discovery) and s.safe and #s.enemies==0 and not s.invisible
        and s.hp/s.max_hp>=.98 and s.can_read and not s.poisoned
        and not s.teleporting and not s.confused and not s.petrifying and not s.immobile and not s.mesmerised
        and not s.transformed and not s.berserk and not s.recent_contact
end

-- Stair cooldown belongs to the level we retreated to. Short repeat
-- retreats increase the cooldown; emergency ascent is never restricted.
function P.retreat_record(previous,turn,quick)
    local count=quick and math.min(3,(previous and previous.count or 0)+1) or 1
    return {count=count,hold_until=turn+12*count,blocked_until=turn+60*count,
        prefer_until=turn+240*count}
end

-- A lost relative position is not evidence that every downstairs is
-- dangerous. Preserve the observed native stair feature across auto-travel.
function P.stair_constraints(retreat,turn,anchor)
    if not retreat then return false,false,false,false end
    local hold=turn<retreat.hold_until
    local known=anchor or type(retreat.return_entry)=="string" and retreat.return_entry:match("^stone_stairs_down")~=nil
    local blocked=turn<retreat.blocked_until and (known or hold)
    -- If no usable alternative is found, allow a fully recovered retry
    -- after a short additional delay, rather than burn up to 180 turns.
    local retry=blocked and not hold and turn>=retreat.hold_until+12
    return hold,blocked,blocked and not known,retry
end

function P.return_stair(retreat,anchor,at_anchor,feature)
    if anchor then return at_anchor end
    return retreat and retreat.return_entry~=nil and feature==retreat.return_entry or false
end

-- Reverse BFS across successive observations. Unlike A* partial steps,
-- this finds a complete route even when the path initially leads away from
-- the closest staircase. Map-relative coordinates survive player movement.
-- The transient search is not stored in c_persist.
function P.reverse_stairs(s)
    local f,plan=s.stair_frame,s.stair_planner
    if not f or not plan or not s.stairs_down then return nil,"unavailable" end
    local preferred,allowed={},{}
    for _,pos in ipairs(s.stairs_down) do
        local c=s.grid(pos.x,pos.y)
        if c and c.walk and not c.occupied and c.down and not c.down_blocked then
            local k=(pos.x+f.x)*512+pos.y+f.y
            allowed[#allowed+1]=k
            if not c.down_avoid then preferred[#preferred+1]=k end
        end
    end
    table.sort(preferred);table.sort(allowed)
    if #allowed==0 then return nil,"unavailable" end
    local signature=f.shape..":"..table.concat(preferred,",")..":"..table.concat(allowed,",")
    local function seed(roots)
        plan.queue={};plan.next={};plan.at=1
        for _,k in ipairs(roots) do
            plan.queue[#plan.queue+1]=k
            plan.next[k]=k
        end
    end
    if plan.signature~=signature then
        plan.active=true;plan.signature=signature
        plan.all=#preferred==0 or #preferred==#allowed
        seed(plan.all and allowed or preferred)
    end
    local origin=f.x*512+f.y
    local function next_step()
        local k=plan.next[origin]
        if k==nil then return end
        if k==origin then return {d=0} end
        local dx,dy=math.floor(k/512)-f.x,k%512-f.y
        -- Every actual step is revalidated against live adjacent terrain.
        local c=s.grid(dx,dy)
        if math.abs(dx)<=1 and math.abs(dy)<=1 and c and c.walk and not c.occupied and not c.invisible then
            return {d=1,dx=dx,dy=dy}
        end
        plan.signature=nil
        return nil,"planning"
    end
    local route,status=next_step()
    if route or status then return route,status end
    local budget=s.path_budget or {left=220}
    while budget.left>0 do
        if plan.at>#plan.queue then
            if plan.all then return nil,"unreachable" end
            plan.all=true;seed(allowed)
        end
        local k=plan.queue[plan.at];plan.at=plan.at+1
        budget.left=budget.left-1
        local x,y=math.floor(k/512),k%512
        for _,d in ipairs(steps) do
            local nx,ny=x+d[1],y+d[2]
            local nk=nx*512+ny
            if nx>=0 and ny>=0 and ny<512 and plan.next[nk]==nil then
                local c=s.grid(nx-f.x,ny-f.y)
                if c and c.walk and not c.occupied and not c.invisible then
                    plan.next[nk]=k
                    plan.queue[#plan.queue+1]=nk
                end
            end
        end
        route,status=next_step()
        if route or status then return route,status end
    end
    return nil,"planning"
end

-- Keep the direction-independent route choice in the pure policy.
function P.descent(s)
    if not s.explored or not s.safe or #s.enemies>0 or s.invisible then return end
    if s.descent_all_blocked then return action("wait",{reason="stairs recovery cooldown"}) end
    local function preferable(c) return c.down and not c.down_blocked and not c.down_avoid end
    local function allowed(c) return c.down and not c.down_blocked end
    -- The known-map stair list lets us skip a fruitless exhaustive search
    -- outright, and guides bounded searches toward distant alternatives.
    local function route_to(goal)
        local hint
        if s.stairs_down then
            local goals={}
            for _,pos in ipairs(s.stairs_down) do
                local c=s.grid(pos.x,pos.y)
                if c and c.walk and not c.occupied and goal(c) then goals[#goals+1]=pos end
            end
            if #goals==0 then return end
            hint=P.goal_hint(goals)
        end
        return P.navigation_path(s,goal,nil,hint)
    end
    if preferable(s.here) and not s.descent_hold then return action("down") end
    -- A real loop activates a consistent complete route. Following a
    -- reverse BFS tree strictly reduces path distance, so former cycle
    -- edges cannot prevent passage through the only valid corridor.
    if s.stair_frame and s.stair_planner and (s.nav_edge_ok or s.stair_planner.active)
        and not s.descent_hold and not s.descent_blocked then
        local route,status=P.reverse_stairs(s)
        if route then
            if route.d==0 and allowed(s.here) then return action("down") end
            if route.d>0 then
                return action("move",{dx=route.dx,dy=route.dy,reason="complete stair route",navigation=true})
            end
        end
        if status=="planning" or status=="unreachable" then return nil,status end
    end
    local route=route_to(preferable)
    if route and route.d>0 then
        return action("move",{dx=route.dx,dy=route.dy,reason="alternate downstairs",navigation=true})
    end
    if s.descent_hold then
        return action("wait",{reason="stairs recovery cooldown"})
    end
    if s.descent_blocked then
        if s.descent_retry and s.hp/s.max_hp>=.98 and not s.poisoned and not s.teleporting
            and not s.confused and not s.petrifying and not s.immobile then
            -- Alternative routes are still preferred above. When none is
            -- available, a recovered character may retry the return stair.
            if s.here.down and not s.here.occupied then
                return action("down",{reason="recovered stair retry"})
            end
            route=route_to(function(c) return c.down end)
            if route and route.d>0 then
                return action("move",{dx=route.dx,dy=route.dy,reason="recovered stair retry",navigation=true})
            end
            return nil
        end
        return action("wait",{reason="stairs recovery cooldown"})
    end
    if allowed(s.here) then return action("down") end
    route=route_to(allowed)
    if route and route.d>0 then
        return action("move",{dx=route.dx,dy=route.dy,reason="downstairs after cooldown",navigation=true})
    end
end

-- An explored component can be topologically separate from the rest of
-- its level (e.g. isolated shops behind transparent walls). A local walk
-- will never reach its downstairs. Prove the absence of a reachable down
-- stair WITHOUT temporary navigation bans before taking a different exit.
function P.disconnected_exit(s)
    if not s.explored or not s.safe or #s.enemies>0 or s.invisible
        or s.immobile or s.confused or s.descent_hold or s.descent_blocked or s.descent_all_blocked then return end
    local down,status=P.path(s.grid,function(c) return c.down and not c.down_blocked end,nil,nil,nil,s.path_budget)
    if down then
        if down.d==0 and s.here.down then return action("down") end
        if down.d>0 then return action("move",{dx=down.dx,dy=down.dy,reason="reachable downstairs",navigation=true}) end
    end
    if status~="unreachable" then return end
    -- First prove that the normally reachable upstairs is also absent.
    -- Do not use a heuristic partial path as proof of disconnection.
    if s.may_ascend then
        if s.here.up then return action("up",{reason="disconnected floor: alternate entry"}) end
        local up,up_status=P.path(s.grid,function(c) return c.up end,nil,nil,nil,s.path_budget)
        if up and up.d>0 then
            return action("move",{dx=up.dx,dy=up.dy,reason="disconnected floor: alternate entry",navigation=true})
        end
        if up_status~="unreachable" then return end
    end
    -- Escape hatches are one-way and should not replace regular stairs
    -- or normal exploration. They ARE valid exits from a sealed component
    -- after a blink/teleport, when neither regular stair can be reached.
    if s.poisoned or s.teleporting or s.hp/s.max_hp<.98 then return end
    local function hatch(upwards)
        local goal=function(c) return (upwards and c.hatch_up or not upwards and c.hatch_down) and not c.occupied end
        local route,why=P.path(s.grid,goal,nil,nil,nil,s.path_budget)
        if route then
            if route.d==0 then return action(upwards and "up" or "down",{reason="disconnected floor: escape hatch"}) end
            return action("move",{dx=route.dx,dy=route.dy,reason="disconnected floor: escape hatch",navigation=true})
        end
        return nil,why
    end
    if s.may_ascend then
        local a,why=hatch(true)
        if a then return a end
        if why~="unreachable" then return end
    end
    return hatch(false)
end

-- On failed autoexplore, visit a reachable frontier first. Then use
-- recent movement history to prefer less-visited squares, not a fixed
-- northward step. Do not descend an unconfirmed floor or ascend in peace.
local function safe_navigation(s)
    local function frontier(c,x,y)
        return (x~=0 or y~=0) and c.frontier and (not s.visits or s.visits(x,y)==0)
    end
    if not s.explored and s.has_frontier~=false then
        -- This is a recovery action, not the native full-floor search. If
        -- no local frontier is reachable, continue movement instead of
        -- exhausting the native Lua time budget scanning the whole level.
        local route=P.navigation_path(s,frontier,500)
        if route and route.d>0 then
            return action("move",{dx=route.dx,dy=route.dy,reason="reachable frontier",navigation=true})
        end
    end
    local best,score
    for _,d in ipairs(steps) do
        if viable(s,d[1],d[2]) then
            local r=s.visits and s.visits(d[1],d[2]) or 0
            -- If the loop occupies the only exit, leave it usable instead
            -- of freezing. Otherwise choose a different, less-visited tile.
            if s.nav_edge_ok and not s.nav_edge_ok(0,0,d[1],d[2]) then r=r+10000 end
            if not score or r<score then best,score=d,r end
        end
    end
    if best then return action("move",{dx=best[1],dy=best[2],reason="least-visited recovery",navigation=true}) end
    return action("wait",{reason="no reachable recovery tile"})
end

-- Crawl exposes the minimum expected HP after current poison resolves.
-- Do not spend a scarce curing potion on every trivial re-poisoning bite.
function P.poison_danger(s)
    if not s.poisoned then return false end
    local survival=s.poison_survival
    if type(survival)~="number" then return true end
    return survival<=s.max_hp*.55 or s.hp-survival>=s.max_hp*.20
end
function P.poison_critical(s)
    return s.poisoned and type(s.poison_survival)=="number"
        and s.poison_survival<=math.max(2,math.floor(s.max_hp*.15))
end
function P.potion_discovery_allowed(s)
    return P.discovery_allowed(s) and not s.transformed and not s.berserk
        and not s.recent_contact and (s.explored and s.exploration_result=="complete" or s.here.up)
        and (not s.heal or not s.cure)
end

-- In the early dungeon an entire weak pack can be much more dangerous
-- than the threat number of any single member. Distant late-game trash
-- must not trigger the same behavior.
function P.pack_pressure(s)
    if not ((s.xl and s.xl<=6) or (not s.xl and s.max_hp<=52)) then return false,false end
    local within6,within3,within2=0,0,0
    for _,m in ipairs(s.enemies) do
        if not m.stationary and not m.restrained then
            local d=dist(0,0,m.x,m.y)
            if d<=6 then within6=within6+1 end
            if d<=3 then within3=within3+1 end
            if d<=2 then within2=within2+1 end
        end
    end
    local pack=within6>=4 or within3>=3
    return pack,pack and (within3>=3 or within2>=2 or s.hp/s.max_hp<.90)
end

-- An observed retreat step that actually breaks line of sight to a
-- dangerous ranged opponent may be worth more than a long projected
-- staircase route. Never infer unseen geometry or run from a fast pursuer.
function P.break_ranged_contact(s,retreat,chase)
    if not retreat or retreat.kind~="move" or not s.cover_from or (chase.fast and (chase.fast.range or 1)<=math.max(2,chase.fast.reach or 1)) or chase.adjacent>=2
        or s.immobile or s.confused or s.mesmerised then return false end
    local x,y=retreat.dx,retreat.dy
    if not x or not y or not viable(s,x,y) or P.risk(s,x,y)>=P.risk(s,0,0)-.5 then return false end
    for _,m in ipairs(s.enemies) do
        if (m.threat or 0)>=2 and (m.range or 1)>=4 and (m.range or 1)>(m.reach or 1)
            and s.cover_from(0,0,m) and not s.cover_from(x,y,m) then return true end
    end
    return false
end

-- Advice is tied to an observed state, not just a fixed turn timer.
function P.advice_state(s)
    local near,threat,names=0,0,{}
    for _,m in ipairs(s.enemies) do
        if dist(0,0,m.x,m.y)<=1 then near=near+1 end
        threat=math.max(threat,m.threat or 0)
        names[#names+1]=m.name or "unknown"
    end
    table.sort(names)
    local pack,pack_urgent=P.pack_pressure(s)
    return {turn=s.turn,level=s.level,hp=s.hp,max_hp=s.max_hp,near=near,pack=pack,pack_urgent=pack_urgent,
        enemies=#s.enemies,threat=threat,invisible=s.invisible,confused=s.confused,
        petrifying=s.petrifying,poison=P.poison_danger(s),mesmerised=s.mesmerised,anchored=s.anchored,
        stalled=(s.stalled_shots or 0)>=3,encounter=table.concat(names,"|")}
end

function P.advice_due(current,previous)
    if not previous or current.level~=previous.level then return "initial" end
    local elapsed=current.turn-previous.turn
    if elapsed<=0 then return end
    if elapsed>=30 then return "interval" end
    local hp,old=current.hp/current.max_hp,previous.hp/previous.max_hp
    local changed=current.invisible and not previous.invisible
        or current.confused and not previous.confused
        or current.petrifying and not previous.petrifying
        or current.poison and not previous.poison
        or current.mesmerised and not previous.mesmerised
        or current.anchored and not previous.anchored
        or current.stalled and not previous.stalled
    if changed or (old>.25 and hp<=.25) or previous.hp-current.hp>=math.max(3,math.ceil(current.max_hp*.25)) then return "worsening" end
    if current.pack and not previous.pack or current.pack_urgent and not previous.pack_urgent then return "encounter" end
    if current.encounter~=previous.encounter and (current.threat>=2 or current.pack) and current.enemies>0 then return "encounter" end
    if elapsed>=2 and (previous.hp-current.hp>=math.max(3,math.ceil(current.max_hp*.12))
        or old>.65 and hp<=.65 or old>.45 and hp<=.45
        or current.threat>=3 and current.threat>previous.threat
        or current.near>=2 and current.near>previous.near
        or current.enemies>=2 and current.enemies>=previous.enemies+2) then
        return "worsening"
    end
end

-- Only public observations: briefly losing LOS is not the same as
-- eliminating a dangerous foe. Bounded even when there is no staircase.
function P.contact_window(previous,s)
    if previous and (previous.level~=s.level or s.turn>=previous.until_turn) then previous=nil end
    local names={}
    for _,m in ipairs(s.enemies) do
        if (m.threat or 0)>=3 or (m.threat or 0)>=2 and (s.hp/s.max_hp<.90 or (s.hp_loss or 0)>0) then
            names[#names+1]=m.name or "unknown"
        end
    end
    if #names>0 then return {level=s.level,until_turn=s.turn+8,only_name=#names==1 and names[1] or nil} end
    if previous and #s.enemies==0 and s.confirmed_kill and previous.only_name==s.confirmed_kill then return end
    return previous
end

-- Wand candidates carry only a checked evocation-menu letter and a visible
-- hostile coordinate. Native CLua validates range, charges and target again.
P.wand_specs={
    [16]={name="light",range=5,priority=85},
    [17]={name="paralysis",range=7,priority=95,hex="Paralyse"},
    [27]={name="iceblast",range=5,priority=65,splash=true},
    [35]={name="acid",range=5,priority=80},
    [36]={name="roots",range=5,priority=100},
    [37]={name="charming",range=7,priority=90,hex="Charm"},
    [38]={name="mindburst",range=7,priority=75,hex="Mindburst"},
    [39]={name="warping",range=5,priority=70,splash=true},
    [40]={name="flame",range=7,priority=45},
    [41]={name="quicksilver",range=7,priority=78}
}
function P.wand_actions(s,target)
    local choices,best,best_score={}
    if s.confused or s.immobile or s.petrifying then return choices end
    for _,m in ipairs(s.enemies) do
        local d=dist(0,0,m.x,m.y)
        for id,slot in pairs(m.wands or {}) do
            local spec=P.wand_specs[id]
            if spec then
                local score=spec.priority + (m.threat or 0)*8 - d
                    + (m==target and 8 or 0)
                    + ((m.pace or 1)>1.05 and (id==36 or id==17 or id==37) and 20 or 0)
                -- Roots do not stop a centaur or caster firing.
                if (m.range or 1)>=4 and (m.range or 1)>(m.reach or 1) then
                    if id==36 then score=score-48 elseif id==16 or id==17 or id==37 then score=score+20 end
                end
                if (m.wounds or 0)>=5 and not (s.stalled_shots and s.stalled_shots>=3) then score=score-24 end
                local candidate=action("wand",{slot=slot,x=m.x,y=m.y,wand_id=id,reason="checked wand of "..spec.name})
                local c=choices[id]
                if not c or score>c.score then candidate.score=score;choices[id]=candidate end
                if not best_score or score>best_score then best,best_score=candidate,score end
            end
        end
    end
    return choices,best
end

local function lost_contact_action(s)
    if s.safe and #s.enemies==0 and not s.invisible and (s.recent_contact or s.qwen_retreat) then
        local a=escape(s)
        if a and (s.qwen_retreat or s.hp/s.max_hp<.85) then return a end
        return action("wait",{reason="recent hostile contact: recheck after one turn"})
    end
end

function P.retreat_intent(s)
    return {level=s.level,until_turn=s.turn+30,last_turn=s.turn,safe_turns=0}
end

function P.advance_retreat(intent,s)
    if not intent or intent.level~=s.level or s.turn>=intent.until_turn then return end
    if intent.last_turn~=s.turn then
        intent.last_turn=s.turn
        local safe=s.safe and #s.enemies==0 and not s.invisible and not s.confused
            and not s.petrifying and not s.mesmerised and not P.poison_danger(s) and (s.hp_loss or 0)==0
        intent.safe_turns=safe and intent.safe_turns+1 or 0
    end
    if intent.safe_turns>=8 then return end
    return intent
end

-- Last resort: accept tactical risk rather than require human input.
function P.fallback(s)
    if s.paralysed then return action("wait") end
    if s.cure and (s.confused or P.poison_danger(s)) then return action("drink",{slot=s.cure}) end
    if s.heal and P.poison_critical(s) then return action("drink",{slot=s.heal}) end
    if s.panic_potion and P.poison_critical(s) then return action("desperate_quaff",{slot=s.panic_potion,reason="critical poison: emergency unknown potion"}) end
    if s.caught then return action("struggle") end
    if s.cancel and s.mesmerised then return action("drink",{slot=s.cancel}) end
    if s.heal and (s.hp/s.max_hp<.65 or s.poisoned and (s.poison_survival or s.hp)<=0) then
        return action("drink",{slot=s.heal})
    end
    if s.panic_potion and s.poisoned and (s.poison_survival or s.hp)<=0 then return action("desperate_quaff",{slot=s.panic_potion,reason="last chance lethal poison"}) end
    local blink=P.blink_escape(s)
    if blink and s.hp/s.max_hp<.65 then return blink end
    if s.can_read and s.teleport and not s.anchored and not s.teleporting and not s.safe then
        return action("read",{slot=s.teleport})
    end
    local best,score,alternative,alt_score
    local _,wand=P.wand_actions(s,nil)
    if wand and s.hp/s.max_hp<.45 then return wand end
    local position=P.reposition(s)
    if position then return position end
    for _,m in ipairs(s.enemies) do
        if m.attackable and not s.confused then return action("attack",{x=m.x,y=m.y}) end
    end
    for _,d in ipairs(steps) do
        if viable(s,d[1],d[2]) then
            local r=P.risk(s,d[1],d[2])+(s.visits and math.min(4,s.visits(d[1],d[2]))*.1 or 0)
            if not score or r<score then best,score=d,r end
            if (not s.retreat_edge_ok or s.retreat_edge_ok(0,0,d[1],d[2]))
                and (not alt_score or r<alt_score) then alternative,alt_score=d,r end
        end
    end
    if alternative and s.retreat_loop and alt_score<=score+2 then
        return action("move",{dx=alternative[1],dy=alternative[2],reason="retreat loop alternative",navigation=true})
    end
    if s.safe and #s.enemies==0 and not s.invisible then
        local contact=lost_contact_action(s)
        if contact then return contact end
        if s.hp<s.max_hp then return action("wait") end
        local descent,status=P.descent(s)
        if descent then return descent end
        if status=="planning" then return safe_navigation(s) end
        return P.disconnected_exit(s) or safe_navigation(s)
    end
    if best then return action("move",{dx=best[1],dy=best[2],reason="autonomous fallback"}) end
    return action("wait",{reason="no better available action"})
end

-- Estimate whether running still has a realistic benefit. Adjacent mobile
-- foes can make pursuit attacks; a faster foe can keep hitting every step.
-- The estimate is deliberately conservative, not a damage simulator.
function P.pursuit(s,retreat)
    local fast,adjacent,closest,engaged=nil,0,nil,0
    for _,m in ipairs(s.enemies) do
        local d=dist(0,0,m.x,m.y)
        if not m.stationary and not m.restrained then
            if d<=1 then adjacent=adjacent+1 end
            if d<=(m.reach or 1) then engaged=engaged+1 end
            if (m.pace or 1)>1.05 and d<=4 and (m.threat or 0)>=2 then
                if not closest or d<closest then fast,closest=m,d end
            end
        end
    end
    local loss=math.max(s.hp_loss or 0,s.pursuit_damage or 0)
    local pressured=fast and closest<=2 or engaged>0 and (s.pursuit_steps or 0)>=2 and loss>0
    local steps_to_stair=retreat and (retreat.kind=="up" and 0 or retreat.reason=="upstairs" and retreat.distance)
    local projected=steps_to_stair and math.max(loss,s.max_hp*.07)*steps_to_stair or nil
    local effective_hp=s.poisoned and math.max(1,math.min(s.hp,s.poison_survival or s.hp)) or s.hp
    local short=steps_to_stair and steps_to_stair<=2 and projected<effective_hp*.8
    local costly=pressured and not short and (engaged>0 or (s.pursuit_steps or 0)>0)
        and (fast~=nil or loss>=s.max_hp*.10 or (s.pursuit_steps or 0)>=3)
    if engaged>0 and projected and projected>=effective_hp*.80 and not short then costly=true end
    return {fast=fast,distance=closest,adjacent=adjacent,engaged=engaged,pressured=not not pressured,
        costly=not not costly,short=not not short,projected=projected}
end

function P.decide(s)
    local hp=s.hp/s.max_hp
    -- Crawl requires a movement command to struggle free from webs/nets.
    -- A bow shot is rejected while held; do not loop on it.
    if s.paralysed then return action("wait",{reason="paralysed"}) end
    if s.cure and P.poison_danger(s) then return action("drink",{slot=s.cure,reason="early dangerous poison"}) end
    if s.heal and P.poison_critical(s) then return action("drink",{slot=s.heal,reason="critical projected poison"}) end
    if s.panic_potion and P.poison_critical(s) then return action("desperate_quaff",{slot=s.panic_potion,reason="critical poison: emergency unknown potion"}) end
    if s.caught then
        if s.heal and hp<.45 then return action("drink",{slot=s.heal}) end
        return action("struggle",{reason="web or net"})
    end
    -- Poison alone is not a reason to run upstairs; recover where safe.
    if s.poisoned and s.safe and #s.enemies==0 and not s.invisible then
        if s.cure and P.poison_danger(s) then return action("drink",{slot=s.cure,reason="dangerous poison"}) end
        if s.heal and (s.poison_survival or s.hp)<=0 then return action("drink",{slot=s.heal,reason="lethal poison"}) end
        if s.panic_potion and (s.poison_survival or s.hp)<=0 then return action("desperate_quaff",{slot=s.panic_potion,reason="last chance lethal poison"}) end
        return action("wait",{reason="monitor poison"})
    end
    local threat,near,petrify,serious,reach_pressure,disable_threat=0,0,false,0,0,false
    local ranged_pressure,strong_ranged,burst=false,false,false
    local fast_ranged=false
    local target,target_score
    for _,m in ipairs(s.enemies) do
        threat=math.max(threat,m.threat or 0)
        local d=dist(0,0,m.x,m.y)
        if d<=1 then near=near+1 end
        if d<=4 and (m.threat or 0)>=2 then serious=serious+1 end
        disable_threat=disable_threat or m.mesmeriser or (m.threat or 0)>=3 and d<=math.max(4,m.range or 1)
        if (m.threat or 0)>=2 and (m.range or 1)>=4 and (m.range or 1)>(m.reach or 1) and d<=m.range then
            ranged_pressure=true
            local fast=(m.pace or 1)>1.15 or m.name=="centaur" or m.name=="centaur warrior"
            fast_ranged=fast_ranged or fast
            if ((m.threat or 0)>=3 or fast or m.name=="ijyb" or m.name=="orc priest") and d>=2 then strong_ranged=true end
        end
        local name=(m.name or ""):lower()
        if d<=3 and (name=="ogre" or name=="two-headed ogre" or name=="ettin" or name=="ijyb")
            and (m.wounds or 0)<5 then burst=true end
        if d<=(m.reach or 1)+1 and (m.threat or 0)>=2 then reach_pressure=reach_pressure+1 end
        petrify=petrify or m.petrify
        if m.attackable then
            local score=(m.petrify and 30 or 0)+(d<=1 and 20 or 0)
                +(m.threat or 0)*3-d+((m.pace or 1)>1.05 and not m.restrained and 5 or 0)
                + ((m.range or 1)>=4 and (m.range or 1)>(m.reach or 1) and 14 or 0)
                + (m.name=="orc priest" and 18 or 0)
                +(s.mesmerised and m.mesmeriser and 80 or 0)
            if not target_score or score>target_score then target,target_score=m,score end
        end
    end
    local danger=#s.enemies>0 or s.invisible or not s.safe
    local pressure=P.pursuit(s,nil)
    local stalled=(s.stalled_shots or 0)>=3 and (threat>=2 or hp<.65)
    local position=not target and P.reposition(s) or nil
    local wand_choices,wand=P.wand_actions(s,target)
    local early_wand=wand and pressure.fast and pressure.distance<=4 and not pressure.fast.restrained
    local early=pressure.fast and pressure.distance<=3 and (hp<.90 or near>0 or s.net~=nil)
    -- Review strong encounters and packs while retreat is still possible.
    -- At full HP Lua may still choose a shot; advice has real alternatives.
    local pack,pack_urgent=P.pack_pressure(s)
    local review=danger and (pack or ranged_pressure or burst or disable_threat or threat>=3 and serious>0 or serious>=2 or reach_pressure>=1 and hp<.90)
    local urgent=pack_urgent or burst and hp<.90 or ranged_pressure and hp<.90 and (s.hp_loss or 0)>=s.max_hp*.12 or (stalled or early_wand) and danger or ((s.qwen_retreat or s.advice_worsened) and danger) or s.mesmerised or s.petrifying or petrify or s.invisible or s.confused or early or P.poison_danger(s)
        or pressure.pressured and hp<.85
        or (danger and (hp<0.64 or (near>=2 and hp<0.90) or (threat>=3 and hp<0.85)
            or (near>0 and (s.hp_loss or 0)>=s.max_hp*.15 and hp<.80)
            or (reach_pressure>=2 and hp<.90) or (reach_pressure>=1 and hp<.80)))
    local emergency=urgent or review
    if s.retreat_loop and target and hp>=.80 and threat<=1 and not pack_urgent and not s.invisible
        and not s.confused and not s.petrifying and not s.mesmerised and not s.immobile
        and not P.poison_danger(s) and (s.hp_loss or 0)==0 and not s.recent_contact then
        return action("attack",{x=target.x,y=target.y,reason="break retreat loop: checked fight"})
    end
    local candidates={}
    local function offer(id,a) if a then candidates[id]=a end end
    if emergency then
        local retreat=escape(s)
        local chase=P.pursuit(s,retreat)
        local healing=(s.heal and (hp<.60 or chase.pressured and hp<.75 or P.poison_critical(s)))
            and action("drink",{slot=s.heal,reason="heal under pursuit"}) or nil
        local cure=(s.cure and (s.confused or P.poison_danger(s))) and action("drink",{slot=s.cure}) or nil
        local cover_escape=P.break_ranged_contact(s,retreat,chase)
        if not chase.costly or cover_escape then offer(1,retreat) end; offer(12,healing); offer(13,cure)
        if target and s.ranged and (hp>=0.45 or s.mesmerised) and not (stalled and wand) and not s.confused and not s.petrifying and not s.invisible then
            offer(18,action("attack",{x=target.x,y=target.y}))
        end
        for id,a in pairs(wand_choices) do offer(id,a) end
        local immediate=s.can_read and not s.immobile and not s.petrifying
        -- A pursuing adjacent enemy gets additional opportunities to attack
        -- while we run. Use known escape resources before health is exhausted.
        local screen=immediate and (burst and near>0 or near>0 and hp<.78 or chase.pressured and hp<.90 or pack_urgent and near>0 or s.mesmerised and hp<.70)
        local fear=screen and s.fear and P.fear_useful(s) and action("read",{slot=s.fear,reason="checked fear susceptible pursuers"})
        local butterflies=screen and s.butterflies and action("read",{slot=s.butterflies,reason="butterfly escape screen"})
        local early_fog=strong_ranged and (s.qwen_retreat or hp<.90 or fast_ranged) and near==0
        local fog=immediate and s.fog and (hp<.78 or strong_ranged) and not s.mesmerised and P.fog_useful(s)
            and action("read",{slot=s.fog,reason="break ranged line of sight"})
        screen=fear or butterflies
        offer(42,fear);offer(43,butterflies);offer(44,fog);offer(45,position)
        local teleport=immediate and s.teleport and not s.anchored and not s.teleporting
            and (hp<.60 or (near>=2 and hp<.80) or chase.costly and hp<.92 or s.mesmerised and hp<.85 or reach_pressure>=2 and hp<.78 or pack_urgent and hp<.82 or burst and hp<.75)
            and action("read",{slot=s.teleport,reason="early pursuit escape"})
        local haste=s.haste and not s.hasted and (burst and near>0 or hp<.60 and near>0 or chase.fast and chase.distance<=3 and hp<.96)
            and not s.confused and not s.immobile and action("drink",{slot=s.haste,reason="create separation"})
        local cancel=s.cancel and (s.mesmerised or s.anchored and (s.blink or s.teleport))
            and action("drink",{slot=s.cancel,reason="remove disabling status"})
        local blink
        if not chase.short and (hp<.65 or chase.costly and hp<.85 or reach_pressure>=2 and hp<.70) then
            blink=P.blink_escape(s)
        end
        offer(10,blink);offer(11,teleport);offer(14,haste);offer(15,cancel)
        if s.invisible and s.sinv_ring and hp>=.60 and not s.confused and not s.immobile and not s.petrifying then
            if s.sinv_ring_open then return action("equip",{slot=s.sinv_ring,gear_name=s.sinv_ring_name,gear_type="ring"}) end
            if s.sinv_remove then return action("remove",{slot=s.sinv_remove,gear_name=s.sinv_remove_name,gear_type="ring",reason="see invisible swap"}) end
        end
        if cure then return cure end
        if healing and (hp<.45 or P.poison_critical(s)) then return healing end
        if s.panic_potion and s.poisoned and (s.poison_survival or s.hp)<=0 then return action("desperate_quaff",{slot=s.panic_potion,reason="last chance lethal poison"}) end
        if cancel then return cancel end
        if retreat and retreat.kind=="up" and not s.immobile and not s.confused then return retreat end
        if chase.short and not s.invisible and not s.petrifying and not s.confused then return retreat end
        if blink and (hp<.45 or chase.costly) then return blink end
        if s.mesmerised then
            -- Movement and controlled blink cannot break this constraint.
            -- Cancellation, teleport, fear or the actual mesmerising enemy
            -- can. Do not send an impossible upstairs recommendation.
            if teleport then return teleport,candidates end
            if screen then return screen end
            if healing then return healing end
            if wand then return wand,candidates end
            if target and not s.confused then return action("attack",{x=target.x,y=target.y,reason="fight mesmeriser"}),candidates end
            return action("wait",{reason="no checked mesmerised action"})
        end
        if screen then return screen end
        if cover_escape then return retreat end
        if fog and (early_fog or hp<.55 or not target or s.qwen_retreat and near==0) then return fog end
        if healing and near>0 then return healing end
        -- A proven throwable net is a chance to immobilise a fast, visible
        -- natural enemy instead of running with it at our heels.
        local runner=chase.fast
        if s.net and runner and runner.nettable and runner.attackable and chase.distance<=3
            and not s.confused and not s.immobile and not s.petrifying
            and (not chase.short) and (hp>=.35 or not teleport) then
            return action("net",{slot=s.net,x=runner.x,y=runner.y,reason="stop fast pursuer"})
        end
        -- Fast pursuers and ineffective bows: use checked combat resources
        -- while there is still time, never hoard them until the killing blow.
        if wand and (stalled or early_wand or burst and (not target or (target.wounds or 0)<5)) and not chase.short and not s.invisible then
            if teleport and hp<.40 then return teleport end
            return wand
        end
        if chase.costly then
            if blink then return blink end
            if haste then return haste end
            if teleport then return teleport end
            if healing then return healing end
            if wand and not s.invisible then return wand end
            if fog then return fog end
            if position then return position end
            -- Last-chance escape: a known nearby stair or a risk-reducing
            -- step can be preferable to another failed shot at critical HP.
            if hp<=.30 and retreat and (not target or stalled or #s.enemies>1)
                and (retreat.distance and retreat.distance<=3 or P.risk(s,retreat.dx or 0,retreat.dy or 0)<P.risk(s,0,0)-.5) then
                return retreat
            end
            if hp<=.22 and s.panic_potion and (not target or stalled or #s.enemies>1) then
                return action("desperate_quaff",{slot=s.panic_potion,reason="critical combat: emergency unknown potion"})
            end
            -- Do not keep walking into unavoidable pursuit attacks. Fight
            -- the checked target where we stand if escape is not realistic.
            if target and not s.confused and not s.invisible and not s.petrifying then
                return action("attack",{x=target.x,y=target.y,reason="stand against costly pursuit"})
            end
        elseif (early or burst) and haste then return haste end
        -- Keep a model-approved retreat as an intention, not a single key.
        -- Critical resources and a clearly suicidal pursuit take priority.
        if s.qwen_retreat and retreat and not chase.costly then return retreat,candidates end
        -- A single almost-dead adjacent foe is sometimes safer to finish
        -- than to expose ourselves to repeated pursuit attacks.
        if target and #s.enemies==1 and near==1 and (target.wounds or 0)>=5
            and hp>=.35 and not s.invisible and not s.confused and not s.petrifying then
            return action("attack",{x=target.x,y=target.y})
        end
        if pack_urgent and retreat and not chase.costly and not s.retreat_loop then
            return retreat,candidates
        end
        if review and not urgent and target and not s.confused then
            return action("attack",{x=target.x,y=target.y,reason="early tactical review"}),candidates
        end
        local fallback=healing or blink or teleport or haste or fog or retreat or wand or position
        if not fallback and hp<=.22 and s.panic_potion and (not target or stalled or #s.enemies>1) then
            return action("desperate_quaff",{slot=s.panic_potion,reason="critical combat: emergency unknown potion"})
        end
        if not fallback and not s.invisible and target and not s.confused then
            fallback=action("attack",{x=target.x,y=target.y})
        end
        if not fallback then fallback=screen_wait(s,3) end
        return fallback or action("pause",{reason="no checked emergency action"}),candidates
    end
    if danger then
        if target and not s.confused then return action("attack",{x=target.x,y=target.y}) end
        return escape(s) or position or screen_wait(s,24,true) or action("pause",{reason="unresolved threat"})
    end
    if s.poisoned and s.cure and P.poison_danger(s) then return action("drink",{slot=s.cure}) end
    if s.poisoned then return action("wait",{reason="monitor poison"}) end
    local contact=lost_contact_action(s)
    if contact then return contact end
    if hp<0.98 then return action("rest") end
    -- If exploration repeatedly re-engages a genuine threat, finish the
    -- retreat even when that threat briefly leaves sight. Keep emergency
    -- actions above this block so real danger is never ignored by a detour.
    if s.mixed_retreat and s.may_ascend and not s.immobile and not s.confused then
        if s.here.up then return action("up",{reason="complete committed retreat"}) end
        local route=P.navigation_path(s,function(c) return c.up end)
        if route and route.d>0 then
            return action("move",{dx=route.dx,dy=route.dy,reason="committed retreat",navigation=true})
        end
        return safe_navigation(s)
    end
    local stair_recovery=s.explored and s.stair_frame and s.stair_planner
        and (s.nav_edge_ok or s.stair_planner.active)
        and not s.descent_hold and not s.descent_blocked
    if s.seek_shop and not s.here.unvisited_shop and not stair_recovery then
        local shop=P.navigation_path(s,function(c) return c.unvisited_shop end)
        if shop and shop.d>0 then return action("move",{dx=shop.dx,dy=shop.dy,reason="shop",navigation=true}) end
    end
    if s.explored then
        local descent,status=P.descent(s)
        if descent then return descent end
        if status=="planning" then return safe_navigation(s) end
        return P.disconnected_exit(s) or safe_navigation(s)
    end
    if s.nav_edge_ok then return safe_navigation(s) end
    return action("explore")
end

function P.action_id(s,a)
    if a.kind=="wand" then return a.wand_id end
    if a.kind=="blink" then return 10 end
    if a.kind=="desperate_quaff" then return 46 end
    if a.kind=="attack" and s.ranged then return 18 end
    if a.kind=="move" and a.reason=="clear blocked shot" then return 45 end
    if a.kind=="up" or a.kind=="move" and (a.reason=="upstairs" or a.reason=="separation" or a.reason=="committed retreat") then return 1 end
    if a.kind=="drink" and a.slot~=nil then
        if a.slot==s.heal then return 12 elseif a.slot==s.cure then return 13 elseif a.slot==s.haste then return 14 elseif a.slot==s.cancel then return 15 end
    elseif a.kind=="read" and a.slot~=nil then
        if a.slot==s.teleport then return 11 elseif a.slot==s.fear then return 42 elseif a.slot==s.butterflies then return 43 elseif a.slot==s.fog then return 44 end
    end
end

-- Preserve checked same-observation alternatives for telemetry-only
-- decisions (advisor cooldown, unavailable advisor). If the final command
-- was overridden, do not attribute old alternatives to it.
function P.learning_choices(s,a,checked,order,same)
    local id=P.action_id(s,a)
    if not id then return end
    local ids,offered={0,id},{[id]=a}
    if not checked or not checked[id] or not same(checked[id],a) then return ids,offered end
    for _,other in ipairs(order) do
        if other~=id and checked[other] and #ids<16 then
            ids[#ids+1]=other
            offered[other]=checked[other]
        end
    end
    return ids,offered
end

-- Accept advice only from the same observation's offered candidate set.
function P.choose(fallback, candidates, id)
    if type(id)=="number" and id~=0 and candidates[id] then return candidates[id] end
    return fallback
end
return P
