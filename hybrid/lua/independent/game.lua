local last_poisoned=false
-- DCSS 0.35 public CLua adapter. No legacy bot code or private game state.
local root=MILA_NEXT_ROOT or ""
local P=assert(loadfile(root.."rc/mila_policy.lua"))()
local active=MILA_NEXT_AUTO ~= false
local snapshot=assert(loadfile(root.."rc/mila_telemetry.lua"))()
local last_turn,last_hp,last_level,last_kind=nil,nil,nil,nil
local explored=false
local exploration_result=nil
-- Local relative-coordinate navigation memory. The client API deliberately
-- exposes only player-relative positions. Reset the frame after auto-travel.
local nav={x=0,y=0,visits={},motion={},avoid={},anchor=false}
local mixed={history={},avoid={}}
local stair_planner={}
local retreats={}
local last_descent=nil
local function reset_nav(anchor)
    nav={x=0,y=0,visits={},motion={},avoid={},anchor=anchor}
    stair_planner={}
end
local function note_visit()
    nav.visits[#nav.visits+1]={x=nav.x,y=nav.y}
    if #nav.visits>64 then table.remove(nav.visits,1) end
end
local function visit_count(x,y)
    local n=0
    for _,v in ipairs(nav.visits) do
        if v.x==nav.x+x and v.y==nav.y+y then n=n+1 end
    end
    return n
end
local last_shop=nil
local client=nil
local control=MILA_HYBRID_CONTROL_RUN
local last_advice=nil
local learning_pending={}
local last_learning_sample=-1000
local qwen_intent=nil
local recent_contact=nil
local stalled_shots=0
local last_fog_turn=-1000
local probed=false
local shop_pending=false
local last_action=nil
local failed={}
local last_skill_turn=-1000
local pending_sinv=false
local screen_waits=0
local pursuit_steps,pursuit_damage=0,0
local last_pursuit_turn=nil
local checked_attack=false
local discovering_scroll=false
local discovery_attempted={}
local native_hp_check=af_hp_is_low
-- The native generic autofight threshold is still in effect for every
-- manual action. Only a specific, checked Lua attack may override it.
function af_hp_is_low()
    if active and checked_attack then return false end
    if native_hp_check then return native_hp_check() end
    local hp,max=you.hp()
    return hp*2<=max
end
local function norm(it)
    return tostring(it.name()):lower():gsub("scrolls of","scroll of"):gsub("potions of","potion of")
end
local function letter(it)
    local l=it and items.index_to_letter(it.slot)
    return l and l:match("^[a-zA-Z]$") and l or nil
end
local function known(name)
    for _,it in ipairs(items.inventory()) do
        if it.is_identified and norm(it):find(name,1,true) and letter(it) then return it end
    end
end
local function unknown_consumable()
    local potion,scroll
    for _,it in ipairs(items.inventory()) do
        if not it.is_identified and letter(it) then
            local kind=it.class():lower()
            if kind:find("potion",1,true) and (not potion or it.quantity>potion.quantity) then potion=it end
            if kind:find("scroll",1,true) and (not scroll or it.quantity>scroll.quantity) then scroll=it end
        end
    end
    -- Prioritize unknown emergency supplies using only visible type/quantity.
    -- If no escape scroll is known, identify a scroll before surplus potions;
    -- otherwise identify potions when healing/curing are still missing.
    -- Healing and poison treatment have caused more avoidable deaths than
    -- a missing enchantment. Spend an identify scroll on those unknown
    -- potion stacks first; when both remedies exist, seek escape scrolls.
    if potion and (not known("potion of heal wounds") or not known("potion of curing")) then return potion end
    if scroll and not known("scroll of blinking") and not known("scroll of teleportation") then return scroll end
    if potion and scroll and scroll.quantity>potion.quantity then return scroll end
    return potion or scroll
end
local function enchant_armour()
    local best,score
    for _,it in ipairs(items.inventory()) do
        if it.equipped and it.is_identified and it.is_enchantable and it.ac and not it.is_melded then
            local n=it.ac
            if not best or n>score then best,score=it,n end
        end
    end
    return best
end
local function log(s) crawl.stderr(s) end
-- Native level-up callback, independent Minotaur Hunter policy.
function choose_stat_gain()
    if not active then return "" end
    log("MILA_NEXT STAT_GAIN dexterity")
    return "d"
end
function auto_experience() return active end
-- Native callbacks select a verified item, not an arbitrary sequence of keys.
function c_choose_identify()
    if not active then return "" end
    local it=unknown_consumable()
    if it then log("MILA_NEXT IDENTIFY "..norm(it).." slot="..tostring(letter(it))) end
    return letter(it) or ""
end
function c_choose_enchant_weapon()
    if not active then return "" end
    local it=items.equipped_at("weapon")
    return it and it.is_enchantable and letter(it) or ""
end
function c_choose_enchant_armour()
    if not active then return "" end
    return letter(enchant_armour()) or ""
end
function c_choose_brand_weapon()
    if not active then return "" end
    local it=items.equipped_at("weapon")
    if it and it.is_identified and it.is_ranged and it.is_enchantable and not it.branded then
        return letter(it) or ""
    end
    return ""
end
function c_answer_prompt(prompt)
    if not active or not crawl.game_started() then return nil end
    local msg=tostring(prompt or "")
    local lower=msg:lower()
    -- Purchase confirmation passes a null prompt in native 0.35. Only
    -- authorize the single revalidated purchase for which we opened a shop.
    if msg=="" and shop_pending then
        shop_pending=false
        log("MILA_NEXT PROMPT approved checked purchase")
        return true
    end
    if lower=="save game and exit?" or lower=="save game and return to main menu?" then return true end
    -- A discovery read may turn out to open an unknown mandatory target
    -- menu. The queued Escape cancels it; approve only the cancellation.
    if discovering_scroll and (lower=="are you sure you want to cancel this blink?"
        or lower=="really abort (and waste the scroll)?") then
        log("MILA_NEXT DISCOVERY cancel unexpected target")
        return true
    end
    -- Never consent to an unknown danger, abandoning the run, friendly fire,
    -- or an unplanned item use. A cancelled action is handled by the ready hook.
    log("MILA_NEXT PROMPT declined "..msg:sub(1,180))
    return false
end
local function pause(reason)
    active=false
    learning_pending={}
    crawl.enable_more(true);crawl.more_autoclear(false)
    crawl.mpr("MILA NEXT paused: "..reason.." (F6 resumes)")
    log("MILA_NEXT PAUSE "..reason)
end
function mila_next_toggle()
    active=not active
    learning_pending={}
    crawl.enable_more(not active);crawl.more_autoclear(active)
    last_kind=nil
    crawl.mpr(active and "MILA NEXT active" or "MILA NEXT paused")
    log("MILA_NEXT TOGGLE "..tostring(active))
end
local last_ui_command=nil
local function check_ui_control()
    if not control then return end
    local chunk=loadfile(root.."mila_bridge_"..control.."/ui-active.lua")
    if not chunk then return end
    local id,desired=chunk()
    if type(id)~="string" or #id~=16 or not id:match("^[0-9a-f]+$") or type(desired)~="boolean" or id==last_ui_command then return end
    last_ui_command=id
    active=desired
    learning_pending={}
    crawl.enable_more(not active);crawl.more_autoclear(active)
    last_kind=nil
    crawl.mpr(active and "MILA NEXT active" or "MILA NEXT paused")
    log("MILA_NEXT CONTROL "..id.." "..tostring(active))
end
function mila_next_status()
    check_ui_control()
    local msg="MILA NEXT "..(active and "active" or "paused").." | "..tostring(last_kind or "ready")
    crawl.mpr(msg);log(msg)
end

local function init_client()
    if not MILA_HYBRID_RUN or client then return end
    local path=root.."mila_bridge_"..MILA_HYBRID_RUN.."/client.lua"
    local chunk=assert(loadfile(path))
    client=chunk().new(MILA_HYBRID_RUN,80)
end

local function ranged_score(it)
    if not it or not it.is_ranged or not it.damage or not it.delay then return nil end
    local plus=it.is_identified and tonumber(norm(it):match("([+-]%d+)")) or 0
    return P.ranged_score(it.damage,it.delay,plus,it.is_identified and it.branded or false)
end
local function armour_score(it)
    if not it or not it.ac then return nil end
    local plus=it.is_identified and tonumber(norm(it):match("([+-]%d+)")) or 0
    return P.armour_score(it.ac,it.encumbrance or 0,plus)
end
-- Acquirement exposes the real offered items through CLua before the native
-- menu opens. Choose only a checked offer; gold is the conservative default.
function c_choose_acquirement()
    if not active then return 0 end
    local offers=items.acquirement_items(1) or {}
    local current=items.equipped_at("weapon")
    local baseline=ranged_score(current) or 0
    for _,owned in ipairs(items.inventory()) do
        if owned.is_identified and not owned.is_useless then baseline=math.max(baseline,ranged_score(owned) or 0) end
    end
    local best,bestscore=0,-math.huge
    for i,it in ipairs(offers) do
        local score=nil
        local name=norm(it)
        if name:find("gold",1,true) and it.class():lower():find("gold",1,true) then score=10
        elseif not it.is_useless then
            local ranged=ranged_score(it)
            if ranged and ranged>baseline*1.12 then score=100+math.min(100,ranged-baseline)
            elseif it.ac and it.equip_type and it.equip_type~="shield" then
                local equipped=items.equipped_at(it.equip_type)
                if not equipped then score=40
                elseif armour_score(it) and armour_score(equipped) and armour_score(it)>armour_score(equipped)+1 then score=30 end
            elseif it.equip_type=="ring" and items.slot_is_available("ring") then score=25 end
        end
        if score and score>bestscore then best,bestscore=i,score end
    end
    if best>0 then log("MILA_NEXT ACQUIREMENT choice="..best.." "..norm(offers[best])) end
    return best
end
-- Extend native autopickup only for potentially useful gear, not duplicate
-- clubs or entire piles of interchangeable equipment.
add_autopickup_func(function(it,name)
    if not active or it.is_useless then return nil end
    local eq=it.equip_type
    if not eq then return nil end
    if it.is_ranged then
        local score=ranged_score(it)
        local best=0
        for _,owned in ipairs(items.inventory()) do best=math.max(best,ranged_score(owned) or 0) end
        return score~=nil and score>best*1.12 or nil
    end
    if it.ac and not it.is_shield() then
        local score=armour_score(it)
        local best=nil
        for _,owned in ipairs(items.inventory()) do
            if owned.equip_type==eq and owned.ac then
                best=math.max(best or -100,armour_score(owned))
            end
        end
        if best==nil or score>best+1 then return true end
    end
    return nil
end)
local consumable_names={
    ["potion of heal wounds"]="heal",["potion of curing"]="cure",
    ["scroll of butterflies"]="butterflies",["scroll of fear"]="fear",["scroll of fog"]="fog",
    ["scroll of teleportation"]="teleport",["potion of haste"]="haste",
    ["scroll of blinking"]="blink",["potion of cancellation"]="cancel",
    ["scroll of enchant weapon"]="enchant_weapon",["scroll of enchant armour"]="enchant_armour",
    ["scroll of identify"]="identify",["scroll of brand weapon"]="brand_weapon",
    ["scroll of acquirement"]="acquirement",["potion of experience"]="experience"}
local function consumable_kind(name)
    return name:find("^scroll of ") and "read" or "drink"
end
local function item_info()
    local result={consumables={},wands={}}
    local weapon=items.equipped_at("weapon")
    result.ranged=weapon and weapon.is_ranged or false
    for _,it in ipairs(items.inventory()) do
        local n=norm(it)
        if it.slot and n:find("throwing net",1,true) and it.is_throwable then
            local actual=items.inslot(it.slot)
            if actual and norm(actual):find("throwing net",1,true) and actual.is_throwable then result.net=it.slot end
        end
        if it.is_identified and type(it.plus)=="number" and it.plus>0 and it.slot and it.class():lower():find("wand",1,true) then
            for id,spec in pairs(P.wand_specs) do
                if n:find("wand of "..spec.name,1,true) and letter(it) then result.wands[id]=letter(it) end
            end
        end
        if it.is_identified and letter(it) then
            for name,key in pairs(consumable_names) do
                if n:find(name,1,true) then
                    local label=letter(it)
                    local kind=consumable_kind(name)
                    -- Category hotkeys overlap in 0.35; use the actual
                    -- read/quaff menu, never interpret a label as a pack index.
                    if not failed[kind..":"..label.."::"] then
                        result[key]=label
                        if key=="enchant_weapon" then result.enchant_weapon_count=it.quantity end
                        result.consumables[kind..":"..label]=name
                    end
                end
            end
        end
    end
    return result
end
-- Check the actual visible landing tile again immediately before reading.
-- Normal controlled Blink, not Zot/Orb fuzzy landings or inhibited movement.
-- 0.35 uses separate category letters. CLua item.slot is the displayed
-- letter, not the physical pack index accepted by items.fire/inslot.
-- Resolve through the native evocation menu, which filters by category.
local function wand_item(slot,id)
    local spec=P.wand_specs[id]
    if not spec or type(slot)~="string" or not slot:match("^[a-zA-Z]$") then return end
    for _,it in ipairs(items.inventory()) do
        if letter(it)==slot and it.is_identified and it.class():lower():find("wand",1,true)
            and norm(it):find("wand of "..spec.name,1,true) and type(it.plus)=="number" and it.plus>0 then return it end
    end
end
-- DCSS's public native ray follows exactly the known map, including the
-- first intervening actor. A clear LOS alone does NOT mean a clear shot.
local function clear_shot(x,y,sx,sy,piercing)
    local path=view.beam_path(x,y,sx or 0,sy or 0,piercing and 1 or 0,true)
    if type(path)~="table" or #path==0 then return false,false end
    for _,cell in ipairs(path) do
        local px,py=cell[1],cell[2]
        if px==x and py==y then return true,false end
        local m=monster.get_monster_at(px,py)
        if m and m:attitude()~=0 then return false,true end
        if not piercing and m then return false,false end
    end
    return false,false
end
local function fearable(m,status)
    -- Native can_feel_fear requires a suitable holiness, non-berserk /
    -- non-frenzied and no clarity. Clarity may be unknown; conservatively
    -- exclude visible immunities and the public infinite-will sentinel.
    local st=status:lower()
    return (m:holiness("natural") or m:holiness("plant") or m:holiness("demonic") or m:holiness("holy"))
        and m:wl()<125 and not st:find("berserk",1,true) and not st:find("frenz",1,true)
        and not st:find("clarity",1,true) and not st:find("fear",1,true) and not st:find("flee",1,true)
end
local function gear_action(it,kind)
    return {kind=kind or "equip",slot=it.slot,gear_name=norm(it),gear_type=it.equip_type}
end
local function gear_item(a)
    for _,it in ipairs(items.inventory()) do
        if it.slot==a.slot and it.equip_type==a.gear_type and norm(it)==a.gear_name
            and it.is_identified and not it.is_melded
            and (a.kind=="remove" and it.equipped or a.kind=="equip" and not it.equipped) then return it end
    end
end
local function wand_allowed(slot,id,x,y,m)
    local spec=P.wand_specs[id]
    local it=wand_item(slot,id)
    if not spec or not it
        or you.confused() or you.berserk() or you.paralysed() or you.petrifying() or you.caught()
        or not m or m:attitude()~=0 or m:is_firewood() or not you.see_cell_no_trans(x,y)
        or failed["wand:"..slot..":"..x..":"..y] then return false end
    local d=P.distance(x,y,0,0)
    if d<1 or d>math.min(spec.range,you.los()) or spec.splash and d<=1 then return false end
    local piercing=id==16 or id==35 or id==41
    if not clear_shot(x,y,0,0,piercing) then return false end
    if spec.splash or id==36 then
        for dy=-1,1 do for dx=-1,1 do
            local ally=monster.get_monster_at(x+dx,y+dy)
            if ally and ally:attitude()~=0 then return false end
        end end
    end
    if id==35 and m:res_corr()>0 or id==40 and m:res_fire()>0 or id==27 and m:res_cold()>0 then return false end
    if (id==36 or id==17 or id==37) and (m:is_caught() or m:is_constricted() or m:is_stationary()) then return false end
    if id==36 then
        local status=(m:status() or ""):lower()
        if not m:holiness("natural") or status:find("constrict",1,true)
            or status:find("held",1,true) then return false end
        if last_action and last_action.kind=="wand" and last_action.wand_id==36
            and last_action.x==x and last_action.y==y and you.turns()>(last_turn or -1000) and you.turns()-(last_turn or -1000)<=2 then return false end
    end
    if spec.hex then
        local chance=m:defeat_wl(spec.hex,true)
        if type(chance)~="number" or chance<(id==38 and 65 or 55) then return false end
    end
    return true
end
local tactical_ids={1,10,11,12,13,14,15,42,43,44,45,46,16,17,18,27,35,36,37,38,39,40,41}
local function blink_possible()
    if you.confused() or you.silenced() or you.berserk() or you.paralysed() or you.caught()
        or you.petrifying() or you.anchored() or you.mesmerised() or you.status("Fear")
        or you.have_orb() or you.where():match("^Zot:") then return false end
    for _,it in ipairs(items.inventory()) do
        if it.equipped and (norm(it):find("-tele",1,true) or norm(it):find("charlatan's orb",1,true)) then return false end
    end
    return true
end
local function blink_cell(x,y)
    if type(x)~="number" or type(y)~="number" or x%1~=0 or y%1~=0
        or (x==0 and y==0) or P.distance(x,y,0,0)>you.los()
        or not you.see_cell_no_trans(x,y) or view.withheld(x,y)
        or view.invisible_monster(x,y) or monster.get_monster_at(x,y)
        or not view.is_safe_square(x,y) then return nil end
    local f=view.feature_at(x,y)
    if not travel.feature_traversable(f) or f:find("closed_",1,true) or f:find("runed",1,true) then return nil end
    return {walk=true,up=f:match("^stone_stairs_up")~=nil}
end
local function observe(path_budget)
    local hp,max=you.hp()
    local s={hp=hp,max_hp=max,turn=you.turns(),level=you.where(),xl=you.xl(),
        safe=you.feel_safe(),confused=you.confused(),immobile=you.paralysed() or you.caught(),
        petrifying=you.petrifying(),poisoned=you.poisoned(),may_ascend=you.where()~="D:1" and not you.caught() and not you.constricted(),
        enemies={},invisible=false,explored=explored,butterfly_screen=0,screen_waits=screen_waits,
        path_budget=path_budget or {left=220}}
    local info=item_info()
    for k,v in pairs(info) do s[k]=v end
    if s.turn-last_fog_turn<6 then s.fog=nil end
    s.caught=not not you.caught()
    s.paralysed=you.paralysed()
    s.transformed=you.transform()~=""
    s.berserk=you.berserk()
    if you.transform():lower():find("tree",1,true) then s.immobile=true;s.may_ascend=false end
    s.can_read=not you.confused() and not you.silenced() and not you.berserk()
    s.teleporting=you.teleporting()
    s.hasted=you.hasted()
    s.prep_discovery=not s.heal or not s.cure or (not s.blink and not s.teleport)
    s.mesmerised=you.mesmerised()
    s.anchored=you.anchored()
    s.afraid=you.status("Fear")
    if s.blink and blink_possible() then
        s.blink_range=math.min(you.los(),7)
        s.blink_grid=function(x,y)
            if failed["blink:"..s.blink..":"..x..":"..y] then return nil end
            return blink_cell(x,y)
        end
        s.blink_los=function(x,y,m) return view.cell_see_cell_no_trans(x,y,m.x,m.y) end
    end
    s.see_invisible=you.see_invisible()
    s.hp_loss=last_hp and math.max(0,last_hp-hp) or 0
    s.move_cost=you.movement_cost()
    s.poison_survival=you.poison_survival()
    -- Last-chance unknown potion at critically forecast poison or critically
    -- low HP in an unsafe encounter, not routine exploration. Policy still
    -- prefers checked escape/healing when available.
    if (P.poison_critical(s) or s.hp/s.max_hp<=.22 and not s.safe) and not s.cure and not s.heal
        and not s.berserk and not s.paralysed then
        local best
        for _,it in ipairs(items.inventory()) do
            local label=letter(it)
            if label and not it.is_identified and it.class():lower():find("potion",1,true)
                and not failed["desperate_quaff:"..label.."::"]
                and (not best or it.quantity>best.quantity) then best=it end
        end
        s.panic_potion=letter(best)
    end
    s.exploration_result=exploration_result
    s.known_weapon=items.equipped_at("weapon")
    s.enchant_weapon=s.enchant_weapon and (s.enchant_weapon_count or 0)>1 and s.known_weapon and s.known_weapon.is_identified
        and s.known_weapon.is_enchantable and s.enchant_weapon or nil
    s.enchant_armour=s.enchant_armour and enchant_armour() and s.enchant_armour or nil
    s.brand_weapon=s.brand_weapon and s.known_weapon and s.known_weapon.is_identified
        and s.known_weapon.is_ranged and s.known_weapon.is_enchantable and not s.known_weapon.branded and s.brand_weapon or nil
    s.identify=s.identify and unknown_consumable() and s.identify or nil
    local ring=known("ring of see invisible")
    if ring and not ring.equipped and not s.see_invisible then
        s.sinv_ring=ring.slot;s.sinv_ring_name=norm(ring)
        if not items.slot_is_available("ring") then
            local replacement
            for _,it in ipairs(items.inventory()) do
                if it.equipped and it.equip_type=="ring" and it.is_identified and not it.artefact and not it.is_melded then
                    -- Never mistake "protection from fire/cold" for the
                    -- ordinary AC ring. Preserve unique defensive resists.
                    local score,protect=P.ring_score(norm(it),it.plus)
                    if score and not protect and (not replacement or score<replacement.score) then
                        replacement={slot=it.slot,score=score,name=norm(it)}
                    end
                end
            end
            s.sinv_remove=replacement and replacement.slot or nil
            s.sinv_remove_name=replacement and replacement.name or nil
            s.sinv_ring_open=false
        else s.sinv_ring_open=true end
    end
    local los=math.min(you.los(),9)
    local occupied={}
    s.cover_from=function(x,y,m) return view.cell_see_cell_no_trans(x,y,m.x,m.y) end
    s.fire_from=function(x,y,m) return clear_shot(m.x,m.y,x,y,false) end
    for y=-los,los do
        for x=-los,los do
            if (x~=0 or y~=0) and you.see_cell(x,y) then
                local m=monster.get_monster_at(x,y)
                if m then
                    local safe_butterfly=m:attitude()==4 and m:name():lower():find("butterfl",1,true)
                        and not m:is_caught() and not m:is_constricted()
                    occupied[x..":"..y]=not safe_butterfly
                    if safe_butterfly then s.butterfly_screen=s.butterfly_screen+1 end
                    if m:attitude()==0 and not m:is_firewood() then
                        local name=m:name()
                        local clear_los=you.see_cell_no_trans(x,y)
                        local contained=P.contained_enemy(s.safe,m:is_safe(),clear_los,P.distance(x,y,0,0),s.hp_loss)
                        if contained then
                            s.contained=(s.contained or 0)+1
                            if last_turn~=s.turn then log(string.format("MILA_NEXT CONTAINED_ENEMY turn=%d name=%s",s.turn,name)) end
                        else
                            local n=name:lower()
                            local restrained=m:is_caught() or m:is_constricted()
                            local stationary=m:is_stationary()
                            local status=m:status()
                            local pace=P.pace(m:speed_description(),status,s.move_cost)
                            local shot_clear,ally_block=false,false
                            if clear_los and s.ranged then shot_clear,ally_block=clear_shot(x,y,0,0,false) end
                            local shot_rejected=failed["attack::"..x..":"..y]
                            local wands={}
                            for id,slot in pairs(s.wands) do
                                if wand_allowed(slot,id,x,y,m) then wands[id]=slot end
                            end
                            s.enemies[#s.enemies+1]={x=x,y=y,name=name,threat=m:threat(),wands=wands,
                                wounds=m:damage_level(),reach=math.max(1,m:reach_range()),range=math.max(m:range(),m:reach_range(),1),
                                mesmeriser=status:lower():find("mesmeris",1,true)~=nil or status:lower():find("mesmeriz",1,true)~=nil or n=="maggie" or n=="merfolk siren" or n=="merfolk avatar",
                                petrify=n:find("basilisk",1,true)~=nil or n:find("catoblepas",1,true)~=nil,
                                pace=pace,restrained=restrained,stationary=stationary,
                                fearable=not not fearable(m,status),shot_blocked=s.ranged and clear_los and (not shot_clear or not not shot_rejected),
                                ally_blocked=ally_block,
                                nettable=not restrained and not stationary and m:holiness("natural")
                                    and not failed["net:"..tostring(s.net or "")..":"..x..":"..y],
                                attackable=not shot_rejected and clear_los
                                    and (s.ranged and shot_clear or not s.ranged and P.distance(x,y,0,0)==1)}
                        end
                    end
                end
                if view.invisible_monster(x,y) then s.invisible=true end
            end
        end
    end
    -- Only count executed movement turns, not repeated rejected actions.
    if s.turn~=last_pursuit_turn then
        local adjacent=false
        for _,m in ipairs(s.enemies) do
            if not m.restrained and not m.stationary and P.distance(m.x,m.y,0,0)<=(m.reach or 1) then adjacent=true end
        end
        if last_kind=="move" and adjacent then
            pursuit_steps=pursuit_steps+1
            pursuit_damage=math.max(s.hp_loss,pursuit_damage*.70)
        elseif not adjacent or last_kind~="move" then
            pursuit_steps,pursuit_damage=0,0
        end
        last_pursuit_turn=s.turn
    end
    s.pursuit_steps,s.pursuit_damage=pursuit_steps,pursuit_damage
    if s.turn~=last_turn then
        local unchanged=false
        if last_kind=="attack" and last_action and last_action.target_name then
            for _,m in ipairs(s.enemies) do
                if m.name==last_action.target_name and m.x==last_action.x and m.y==last_action.y
                    and m.wounds<=(last_action.target_wounds or 0) then unchanged=true;break end
            end
        end
        stalled_shots=unchanged and stalled_shots+1 or 0
    end
    s.stalled_shots=stalled_shots
    s.blocked_shots=0
    for _,m in ipairs(s.enemies) do if m.shot_blocked then s.blocked_shots=s.blocked_shots+1 end end
    if s.turn~=last_turn and last_action and last_action.target_name and #s.enemies==0 then
        local msg=crawl.messages(1):lower()
        local name=last_action.target_name:lower()
        if msg:find("you kill the "..name.."!",1,true) or msg:find("you kill "..name.."!",1,true) then
            s.confirmed_kill=last_action.target_name
        end
    end
    recent_contact=P.contact_window(recent_contact,s)
    s.recent_contact=not not recent_contact
    -- Unexplained HP loss is a warning, not proof of an invisible enemy.
    if last_hp and hp<last_hp and #s.enemies==0 and not s.poisoned and not s.safe and not last_poisoned then s.invisible=true end
    local cache,shop_cells,frontiers={},{},{}
    local map,frame
    local peaceful=s.safe and #s.enemies==0 and not s.invisible
    -- A sampled map position is independent of nav resets by autoexplore.
    -- Keep it even when a monster entering/leaving sight changes the mode.
    if not s.confused and not s.teleporting and not s.immobile then
        if peaceful or last_kind=="move" or last_kind=="explore" or mixed.until_turn then
            map=view.get_map()
            frame=P.map_frame(map)
            if frame then
                local period=P.note_mixed_navigation(mixed,frame,s.turn,last_action,peaceful)
                if period then
                    log(string.format("MILA_NEXT MIXED_LOOP level=%s turn=%d period=%d retreat=%s",s.level,s.turn,period,tostring(mixed.retreat)))
                end
            end
        else mixed.history={} end
    else mixed={history={},avoid={}} end
    local known_cells
    if peaceful and frame and s.explored and not s.confused and not s.teleporting and not s.immobile then
        s.stair_frame=frame;s.stair_planner=stair_planner
    else
        stair_planner={}
    end
    if peaceful then
        known_cells={}
        s.stairs_down={}
        for _,cell in pairs(map or view.get_map()) do
            known_cells[cell.x*512+cell.y]=cell
            if cell.feature:match("^stone_stairs_down") then
                s.stairs_down[#s.stairs_down+1]={x=cell.x,y=cell.y}
            end
            local k=cell.x..":"..cell.y
            if P.remembered_obstacle(cell) then occupied[k]=true end
            if cell.feature=="enter_shop" and cell.unvisited then shop_cells[k]=true end
            if cell.frontier and cell.traversable and not cell.excluded then frontiers[k]=true end
        end
    end
    local retreat=retreats[s.level]
    local prefer=retreat and s.turn<(retreat.prefer_until or retreat.blocked_until) or false
    if nav.anchor and prefer then
        local f=view.feature_at(-nav.x,-nav.y)
        if not f:match("^stone_stairs_down") or retreat.return_entry and f~=retreat.return_entry then
            nav.anchor=false
        elseif not retreat.return_entry then
            -- Old saves can recover identity while the anchor is valid.
            retreat.return_entry=f
        end
    end
    s.descent_hold,s.descent_blocked,s.descent_all_blocked,s.descent_retry=P.stair_constraints(retreat,s.turn,nav.anchor)
    s.visits=visit_count
    -- Keep loop recovery scoped to non-combat movement. Combat, involuntary
    -- movement and a new coordinate frame must not inherit navigation bans.
    if s.safe and #s.enemies==0 and not s.invisible and not s.confused and not s.immobile and not s.teleporting then
        if last_kind=="move" and last_action and not last_action.navigation then
            nav.motion={};nav.avoid={}
        end
        local period=P.note_navigation(nav,s.turn)
        if period then
            log(string.format("MILA_NEXT NAV_LOOP level=%s turn=%d period=%d pos=%d,%d alternative=avoid-cycle-edges",s.level,s.turn,period,nav.x,nav.y))
        end
        if next(nav.avoid) then
            s.nav_edge_ok=P.edge_filter(nav.avoid,nav.x,nav.y)
        end
    else nav.motion={};nav.avoid={} end
    -- Combat retreat loops have their own bounded, real-map edge filter.
    -- Do not apply peaceful shop/explore bans to an emergency.
    if frame and mixed.retreat and mixed.until_turn and mixed.until_turn>s.turn and next(mixed.avoid) then
        s.retreat_edge_ok=P.edge_filter(mixed.avoid,frame.x,frame.y)
        s.retreat_loop=true
    end
    if peaceful and frame and mixed.until_turn and mixed.until_turn>s.turn and next(mixed.avoid) then
        local pure_edge_ok=s.nav_edge_ok
        local mixed_edge_ok=P.edge_filter(mixed.avoid,frame.x,frame.y)
        s.nav_edge_ok=pure_edge_ok and function(x,y,a,b)
            return pure_edge_ok(x,y,a,b) and mixed_edge_ok(x,y,a,b)
        end or mixed_edge_ok
        s.mixed_retreat=mixed.retreat
    end
    function s.grid(x,y)
        if math.abs(x)>79 or math.abs(y)>79 then return nil end
        local index=x*512+y
        if cache[index] then return cache[index] end
        local k=x..":"..y
        local distant=known_cells and (math.abs(x)>1 or math.abs(y)>1)
        local cell=distant and known_cells[index]
        if distant and not cell then return nil end
        local f=cell and cell.feature or view.feature_at(x,y)
        local v={feature=f,up=f:match("^stone_stairs_up")~=nil,down=f:match("^stone_stairs_down")~=nil,
            hatch_up=f=="escape_hatch_up",hatch_down=f=="escape_hatch_down",shop=f=="enter_shop"}
        v.occupied=occupied[k] or false
        v.unvisited_shop=shop_cells[k] or false
        v.frontier=frontiers[k] or false
        local returning=P.return_stair(retreat,nav.anchor,nav.x+x==0 and nav.y+y==0,f)
        v.down_blocked=v.down and s.descent_blocked and (s.descent_all_blocked or returning)
        -- Stair feature identity survives autoexplore resetting nav.anchor.
        v.down_avoid=v.down and (prefer and returning or retreat and retreat.disconnected_entry==f)
        if cell then
            -- Native public map describes known safe traversability. Use it
            -- only for distant peaceful routing; every actual move is
            -- checked against the live native APIs on the adjacent square.
            v.invisible=not not cell.invisible_monster
            v.walk=cell.traversable and not cell.mapped and not cell.excluded and not cell.unsafe
                and not v.invisible and not f:find("runed",1,true)
        else
            v.invisible=view.invisible_monster(x,y)
            v.walk=view.seen_at(x,y) and travel.feature_traversable(f)
                and view.is_safe_square(x,y) and not v.invisible and (not (s.mesmerised or s.afraid) or not view.withheld(x,y)) and not f:find("runed",1,true)
                and not failed["move::"..x..":"..y]
        end
        if x==0 and y==0 then
            if failed["up:::"] then v.up=false end
            if failed["down:::"] then v.down=false end
        end
        cache[index]=v
        return v
    end
    s.here=s.grid(0,0)
    local upstairs
    function s.upstairs_targets()
        if not upstairs then
            upstairs={}
            for _,cell in pairs(map or view.get_map()) do
                if cell.feature:match("^stone_stairs_up") then
                    upstairs[#upstairs+1]={x=cell.x,y=cell.y}
                end
            end
        end
        return upstairs
    end
    s.seek_shop=next(shop_cells)~=nil
    s.has_frontier=peaceful and next(frontiers)~=nil
    return s
end

local function learning_context(s)
    local enemies={}
    for i,m in ipairs(s.enemies) do
        if i>12 then break end
        local wand_ids={}
        for id in pairs(m.wands or {}) do wand_ids[#wand_ids+1]=id end
        table.sort(wand_ids)
        enemies[i]={name=m.name,x=m.x,y=m.y,threat=m.threat,pace=m.pace,restrained=m.restrained,reach=m.reach,range=m.range,wounds=m.wounds,mesmeriser=m.mesmeriser,wand_options=wand_ids,
            fearable=m.fearable,shot_blocked=m.shot_blocked,ally_blocked=m.ally_blocked}
    end
    return         {level=s.level,xl=s.xl,enemies=#s.enemies,danger=true,
        context={enemies=enemies,poisoned=s.poisoned,confused=s.confused,
            petrifying=s.petrifying,invisible_suspected=s.invisible,mesmerised=s.mesmerised,anchored=s.anchored,
            heal_wounds=s.heal~=nil,curing=s.cure~=nil,
            teleportation=s.teleport~=nil,haste=s.haste~=nil,blinking=s.blink_range~=nil,cancellation=s.cancel~=nil,pursuit_steps=s.pursuit_steps,pursuit_damage=s.pursuit_damage,
            retreat_committed=not not s.qwen_retreat,recent_hp_loss=s.hp_loss,poison_survival=s.poison_survival,
            stalled_shots=s.stalled_shots or 0,recent_contact=not not s.recent_contact,
            blocked_shots=s.blocked_shots or 0,fear=s.fear~=nil,butterflies=s.butterflies~=nil,fog=s.fog~=nil,
            unknown_potion=s.panic_potion~=nil}}
end
local function advise(s,fallback,candidates)
    if not client then return fallback end
    local observation=P.advice_state(s)
    local due=P.advice_due(observation,last_advice)
    if not due then return fallback end
    local ids,offered={0},{}
    for _,id in ipairs(tactical_ids) do if candidates[id] and #ids<16 then ids[#ids+1]=id;offered[id]=candidates[id] end end
    if #ids<2 then return fallback end
    last_advice=observation
    if due=="worsening" then log("MILA_NEXT ADVICE_RECHECK worsening turn="..s.turn) end
    local seq=client:request_v5(s.turn,s.hp,s.max_hp,"critical",ids,learning_context(s))
    last_learning_sample=s.turn
    local trace={seq=seq,candidates=offered,selected=nil}
    for _=1,80 do
        if control and loadfile(root.."mila_bridge_"..control.."/stop.lua") then
            client.pending=nil; return fallback
        end
        local selected,status=client:poll(you.turns())
        if status~="pending" then
            log(string.format("MILA_HYBRID ADVICE emergency %s %s turn=%d seq=%d",status,tostring(selected),s.turn,seq))
            if status=="received" and you.turns()==s.turn then
                local a=P.choose(fallback,offered,selected)
                if selected==1 and candidates[1] then
                    qwen_intent=P.retreat_intent(s)
                    log("MILA_NEXT QWEN_RETREAT committed until="..qwen_intent.until_turn.." level="..s.level.." turn="..s.turn)
                end
                trace.selected=selected
                return a,trace
            end
            return fallback,trace
        end
        crawl.delay(40)
    end
    client.pending=nil
    return fallback,trace
end
local function shop_state()
    local stock,owned={},{}
    for i,entry in ipairs(items.shop_inventory() or {}) do
        stock[#stock+1]={name=tostring(entry[1].name()),price=entry[2],listed=entry[3],slot=tostring(i)}
    end
    for _,it in ipairs(items.inventory()) do
        if it.is_identified then
            local name=tostring(it.name()):lower()
            for _,kind in ipairs({"scroll of blinking","scroll of teleportation","potion of heal wounds","potion of curing","scroll of fear","scroll of identify","scroll of enchant weapon"}) do
                -- Stack names can be plural.
                if name:gsub("scrolls of","scroll of"):gsub("potions of","potion of"):find(kind,1,true) then
                    owned[kind]=(owned[kind] or 0)+(it.quantity or 1)
                end
            end
        end
    end
    local gold=you.gold()
    local signature=you.where()..":"..gold
    for _,it in ipairs(stock) do signature=signature..":"..it.name..":"..it.price end
    return stock,owned,gold,signature
end
local function shop_action(s)
    if not s.safe or #s.enemies>0 or s.invisible or s.hp/s.max_hp<0.98 then return end
    if view.feature_at(0,0)~="enter_shop" then return end
    local stock,owned,gold,signature=shop_state()
    if signature==last_shop then
        if s.here.unvisited_shop and not failed["visit_shop:::"] then return {kind="visit_shop"} end
        return
    end
    last_shop=signature
    local fallback,choices,ids=P.shop_choices(stock,owned,gold)
    if not fallback then
        if s.here.unvisited_shop then return {kind="visit_shop"} end
        return
    end
    if client then
        local offered={0}
        local details={}
        for _,id in ipairs(ids) do
            local a=choices[id]
            offered[#offered+1]=id
            details[#details+1]={candidate=id,name=a.name:sub(1,150),price=a.price,owned=a.owned}
        end
        local seq=client:request_v5(s.turn,s.hp,s.max_hp,"shop",offered,
            {level=s.level,xl=s.xl,enemies=0,danger=false,context={gold=gold,shop_items=details}})
        for _=1,80 do
            if control and loadfile(root.."mila_bridge_"..control.."/stop.lua") then client.pending=nil;return end
            local selected,status=client:poll(you.turns())
            if status~="pending" then
                log("MILA_NEXT SHOP_ADVICE "..status.." "..tostring(selected).." seq="..seq)
                if status=="received" and you.turns()==s.turn then
                    if selected==0 then
                        if s.here.unvisited_shop then return {kind="visit_shop"} end
                        return
                    end
                    fallback=choices[selected] or fallback
                end
                break
            end
            crawl.delay(40)
        end
        client.pending=nil
    end
    local current,_,budget,now=shop_state()
    if now~=signature or budget<fallback.price then return end
    for _,it in ipairs(current) do
        if it.slot==fallback.slot and it.name==fallback.name and it.price==fallback.price then
            local menu_slot=P.price_slot(current,it.price)
            if not menu_slot then
                log("MILA_NEXT SHOP_SKIP ambiguous price "..it.price)
                if s.here.unvisited_shop then return {kind="visit_shop"} end
                return
            end
            log("MILA_NEXT SHOP_BUY "..it.name.." price="..it.price)
            fallback.slot=menu_slot
            return fallback
        end
    end
end
local movement={["-1:0"]="h",["1:0"]="l",["0:-1"]="k",["0:1"]="j",
    ["-1:-1"]="y",["1:-1"]="u",["-1:1"]="b",["1:1"]="n"}
local function signature(a)
    return table.concat({a.kind,tostring(a.slot or ""),tostring(a.dx or a.x or ""),tostring(a.dy or a.y or "")},":")
        ..((a.kind=="equip" or a.kind=="remove") and ":"..(a.gear_name or "") or "")
end
-- Only the final command after all policy overrides is recorded. Candidate
-- zero is not a real action; -1 denotes a Lua action outside the offered set.
-- Record a bounded sample of autonomous tactical decisions too. A
-- telemetry-only request never enters the Qwen queue or waits for a reply.
local function learning_lua_trace(s,a,checked)
    -- Rare checked survival resources should not disappear from the learning
    -- sample simply because a normal shot was recorded a few turns earlier.
    local rare=a.kind=="wand" or a.kind=="blink" or a.kind=="desperate_quaff"
        or a.kind=="move" and a.reason=="clear blocked shot"
        or a.kind=="read" and (a.slot==s.fear or a.slot==s.butterflies or a.slot==s.fog)
        or a.kind=="drink" and (a.slot==s.cancel or a.slot==s.cure or a.slot==s.heal)
    if not client or s.turn<=last_learning_sample then return end
    if #s.enemies==0 and not s.invisible and not s.confused and not s.petrifying and not s.mesmerised and not P.poison_danger(s) then return end
    local ids,offered=P.learning_choices(s,a,checked,tactical_ids,function(x,y) return signature(x)==signature(y) end)
    if not ids then return end
    -- More frequent samples only when genuine alternatives were available.
    -- Sample each checked action at critical HP or after a heavy hit so
    -- the final command is not lost between ordinary sampling intervals.
    local critical=s.hp/s.max_hp<=.45 or (s.hp_loss or 0)>=s.max_hp*.15
    if not rare and not critical and s.turn-last_learning_sample<(#ids>=3 and 6 or 12) then return end
    local seq=client:request_v5(s.turn,s.hp,s.max_hp,"critical",ids,learning_context(s),true)
    if not seq then return end
    last_learning_sample=s.turn
    return {seq=seq,candidates=offered}
end
local function learning_action(trace,s,a,result)
    local actual=-1
    for _,id in ipairs(tactical_ids) do
        local c=trace.candidates[id]
        if c and signature(c)==signature(a) then
            actual=id
            if id==trace.selected then break end
        end
    end
    local source=actual>0 and actual==trace.selected and "qwen" or "lua"
    log(string.format("MILA_HYBRID ACTION seq=%d turn=%d plan=%s candidate=%d source=%s result=%s",
        trace.seq,s.turn,a.kind,actual,source,result==false and "rejected" or "queued"))
    if result==false then
        -- A rejected command is not experience of the alternative chosen
        -- on the same turn; let that actual command get its own sample.
        last_learning_sample=s.turn-12
    else
        learning_pending[#learning_pending+1]={seq=trace.seq,turn=s.turn}
        if #learning_pending>24 then table.remove(learning_pending,1) end
    end
end
local function learning_observe(s)
    local keep={}
    local danger=#s.enemies>0 or s.invisible or not s.safe or s.confused or s.petrifying or s.mesmerised or P.poison_danger(s)
    local function emit(entry,phase)
        log(string.format("MILA_HYBRID OBS seq=%d turn=%d hp=%d max=%d level=%s visible=%d danger=%d phase=%s",
            entry.seq,s.turn,s.hp,s.max_hp,s.level,#s.enemies,danger and 1 or 0,phase))
    end
    for _,entry in ipairs(learning_pending) do
        local elapsed=s.turn-entry.turn
        -- A queued command must actually advance the turn. Rejected/no-op
        -- commands and long jumps never become positive training examples.
        if elapsed>0 and elapsed<=20 then
            if not entry.next and elapsed<=3 then
                emit(entry,"next");entry.next=true
            end
            if entry.next then
                if elapsed>=8 then emit(entry,"later")
                else keep[#keep+1]=entry end
            end
        end
    end
    learning_pending=keep
end
local function maintain_skills(turn)
    if turn-last_skill_turn<100 then return end
    last_skill_turn=turn
    local focus=you.skill("Ranged Weapons")<14 and 2 or 1
    for skill,value in pairs({["Ranged Weapons"]=focus,Fighting=1,Dodging=1,Armour=1}) do
        if you.can_train_skill(skill) and you.skill(skill)<27 and you.train_skill(skill)~=value then
            you.train_skill(skill,value)
        end
    end
    log("MILA_NEXT SKILLS ranged/fighting/dodging/armour")
end
local function upkeep(s)
    if not s.safe or #s.enemies>0 or s.invisible or s.recent_contact or s.poisoned or s.teleporting or s.immobile or s.confused then return end
    if s.can_read and s.identify and s.hp/s.max_hp>=.65 and not s.poisoned and not s.teleporting and not s.immobile then
        return {kind="read",slot=s.identify,reason="identify emergency supplies first"}
    end
    if s.hp/s.max_hp<.98 then return end
    maintain_skills(s.turn)
    if s.experience and not you.berserk() and not you.paralysed() then return {kind="drink",slot=s.experience,reason="known experience potion"} end
    if s.can_read then
        if s.acquirement then return {kind="read",slot=s.acquirement,reason="known acquirement scroll"} end
    end
    -- Select a materially better identified ranged weapon. Native equip
    -- swaps weapons directly; do not remove the old one in advance.
    local current=items.equipped_at("weapon")
    local baseline=ranged_score(current) or 0
    local best,bestscore=nil,baseline
    for _,it in ipairs(items.inventory()) do
        local score=it.is_identified and not it.is_useless and ranged_score(it)
        if score and not it.equipped and score>baseline*1.12 and score>bestscore
            and not failed[signature(gear_action(it))] then best,bestscore=it,score end
    end
    if best then return gear_action(best) end
    if s.can_read and s.brand_weapon then return {kind="read",slot=s.brand_weapon,reason="brand unbranded ranged weapon"} end
    -- Prioritize known useful rings in empty slots or replace clearly worse
    -- ordinary rings after a safe contact window. Unknown artefacts and
    -- unique resistances are deliberately not removed.
    local ring_best,ring_score,ring_old,old_score
    for _,it in ipairs(items.inventory()) do
        if it.equip_type=="ring" and it.is_identified and not it.is_useless and not it.artefact and not it.is_melded then
            local score,protect=P.ring_score(norm(it),it.plus)
            if score then
                if not it.equipped and not failed[signature(gear_action(it))] and (not ring_score or score>ring_score) then
                    ring_best,ring_score=it,score
                elseif it.equipped and not protect and not failed[signature(gear_action(it,"remove"))] and (not old_score or score<old_score) then
                    ring_old,old_score=it,score
                end
            end
        end
    end
    if ring_best then
        if items.slot_is_available("ring") then return gear_action(ring_best) end
        if ring_old and ring_score>old_score+1.5 then
            local a=gear_action(ring_old,"remove");a.reason="safe known ring upgrade";return a
        end
    end
    -- Fill unused compatible slots; never strip blindly.
    for _,it in ipairs(items.inventory()) do
        local eq=it.equip_type
        if not it.equipped and not it.is_useless and eq and eq~="weapon" and eq~="shield" and eq~="offhand"
            and it.is_identified and items.slot_is_available(eq) then
            local a=gear_action(it)
            if not failed[signature(a)] then return a end
        end
    end
    -- Only a strictly better enchantment of the exact same armour/ego.
    -- Use the native item userdata, never the ambiguous pack index.
    for _,it in ipairs(items.inventory()) do
        if it.is_identified and not it.equipped and not it.is_useless and it.ac and it.equip_type and it.equip_type~="shield"
            and type(it.plus)=="number" then
            local old=items.equipped_at(it.equip_type)
            local function profile(i) return {name=norm(i),ac=i.ac,encumbrance=i.encumbrance,plus=i.plus,branded=i.branded,artefact=i.artefact} end
            if old and old.is_identified and not old.is_melded and P.armour_upgrade(profile(it),profile(old)) then
                local a=gear_action(it)
                if not failed[signature(a)] then return a end
            end
        end
    end
    if s.can_read then
        -- Identify consumables first so emergency supplies become available.
        for _,slot in ipairs({s.identify or false,s.enchant_weapon or false,s.enchant_armour or false}) do
            if slot then
                local a={kind="read",slot=slot}
                if not failed[signature(a)] then return a end
            end
        end
        if P.discovery_allowed(s) then
            local best
            for _,it in ipairs(items.inventory()) do
                local label=letter(it)
                local singleton=(s.here.up or s.explored and s.exploration_result=="complete")
                    and (not s.heal or not s.cure or not s.blink and not s.teleport)
                if label and not it.is_identified and it.class():lower():find("scroll",1,true)
                    and (it.quantity>=2 or singleton) and not discovery_attempted[norm(it)]
                    and not failed[signature({kind="discover",slot=label})]
                    and (not best or it.quantity>best.quantity) then best=it end
            end
            if best then return {kind="discover",slot=letter(best),name=norm(best),reason="unknown scroll in safe preparation"} end
        end
    end
    if P.potion_discovery_allowed(s) then
        local best
        for _,it in ipairs(items.inventory()) do
            local label=letter(it)
            if label and not it.is_identified and it.class():lower():find("potion",1,true)
                and it.quantity>=2 and not discovery_attempted[norm(it)]
                and not failed[signature({kind="discover_potion",slot=label})]
                and (not best or it.quantity>best.quantity) then best=it end
        end
        if best then return {kind="discover_potion",slot=letter(best),name=norm(best),reason="safe test of duplicate potion; retain reserve"} end
    end
end
local function checked_consumable(a)
    local expected=a.consumable
    if not expected or not consumable_names[expected] or consumable_kind(expected)~=(a.kind=="blink" and "read" or a.kind)
        or type(a.slot)~="string" or not a.slot:match("^[a-zA-Z]$") then return false end
    for _,it in ipairs(items.inventory()) do
        if it.is_identified and letter(it)==a.slot and norm(it):find(expected,1,true) then
            return true
        end
    end
    return false
end

local function execute(a)
    if a.kind=="pause" then pause(a.reason); return end
    if a.kind=="move" then
        crawl.sendkeys(assert(movement[a.dx..":"..a.dy]))
    elseif a.kind=="up" then crawl.sendkeys("<")
    elseif a.kind=="down" then crawl.sendkeys(">")
    elseif a.kind=="rest" then crawl.sendkeys("5")
    elseif a.kind=="wait" then crawl.sendkeys(".")
    elseif a.kind=="struggle" then crawl.sendkeys("l")
    elseif a.kind=="explore" then crawl.sendkeys("o")
    elseif a.kind=="attack" then
        local m=monster.get_monster_at(a.x,a.y)
        if not m or m:attitude()~=0 then return false end
        local weapon=items.equipped_at("weapon")
        if weapon and weapon.is_ranged and not clear_shot(a.x,a.y,0,0,false) then
            log("MILA_NEXT REJECT blocked projectile path");return false
        end
        checked_attack=true
        local ok,result=pcall(crawl.do_targeted_command,"CMD_PRIMARY_ATTACK",a.x,a.y,true)
        checked_attack=false
        if not ok then error(result) end
        if not result then
            log("MILA_NEXT REJECT attack "..crawl.messages(3):gsub("[\r\n]+"," | "):sub(1,280))
            return false
        end
    elseif a.kind=="wand" then
        local m=monster.get_monster_at(a.x,a.y)
        if not wand_allowed(a.slot,a.wand_id,a.x,a.y,m) then return false end
        log("MILA_NEXT WAND "..P.wand_specs[a.wand_id].name.." target="..a.x..","..a.y.." slot="..a.slot)
        local x,y=a.x,a.y
        local keys="V"..a.slot.."r"..string.rep(x<0 and "h" or "l",math.abs(x))
            ..string.rep(y<0 and "k" or "j",math.abs(y)).."."..string.char(27)
        checked_attack=true
        local ok,result=pcall(crawl.process_keys,keys,true)
        checked_attack=false
        crawl.flush_input()
        if not ok then log("MILA_NEXT WAND_ERROR "..tostring(result));return false end
        if not you.turn_is_over() then log("MILA_NEXT REJECT wand");return false end
    elseif a.kind=="net" then
        -- 0.35 inventory letters overlap between item categories. Verify
        -- the actual numeric slot is still a throwable net before firing.
        local it=items.inslot(a.slot)
        local m=monster.get_monster_at(a.x,a.y)
        if not it or not norm(it):find("throwing net",1,true) or not it.is_throwable
            or not m or m:attitude()~=0 or m:is_caught() or not you.see_cell_no_trans(a.x,a.y) then return false end
        checked_attack=true
        local ok,result=pcall(items.fire,a.slot,a.x,a.y,true)
        checked_attack=false
        if not ok then error(result) end
        if not result then log("MILA_NEXT REJECT net");return false end
    elseif a.kind=="blink" then
        if not checked_consumable(a) or not blink_possible() or not blink_cell(a.x,a.y) then
            log("MILA_NEXT REJECT blink stale landing")
            return false
        end
        -- The native targeter key r explicitly centres on the player.
        -- Then vi directions select the verified relative coordinate;
        -- "." confirms normally, never force-selects an invalid tile.
        local x,y=a.x,a.y
        local keys="r"..a.slot.."r"..string.rep(x<0 and "h" or "l",math.abs(x))
            ..string.rep(y<0 and "k" or "j",math.abs(y)).."."..string.char(27)
        log("MILA_NEXT BLINK target="..x..","..y.." slot="..a.slot)
        local ok,err=pcall(crawl.process_keys,keys,true)
        crawl.flush_input()
        if not ok then log("MILA_NEXT BLINK_ERROR "..tostring(err)) end
        if not you.turn_is_over() then log("MILA_NEXT REJECT blink");return false end
    elseif a.kind=="drink" or a.kind=="read" then
        if not checked_consumable(a) then
            log("MILA_NEXT REJECT stale consumable "..tostring(a.consumable))
            return false
        end
        local key=a.kind=="read" and "r" or "q"
        -- Known spells/items with target callbacks only. Optional area
        -- previews are disabled in next.rc; trailing Escape cancels a
        -- surprising extra menu instead of waiting for a human key.
        log("MILA_NEXT CONSUMABLE "..a.kind.." "..a.consumable.." slot="..a.slot)
        local ok,err=pcall(crawl.process_keys,key..a.slot..string.char(27),true)
        -- Discard any unused cancellation key before trying another action.
        crawl.flush_input()
        if not ok then log("MILA_NEXT CONSUMABLE_ERROR "..tostring(err)) end
        if not you.turn_is_over() then
            log("MILA_NEXT REJECT consumable "..a.consumable)
            return false
        end
    elseif a.kind=="desperate_quaff" then
        local hp,max=you.hp()
        local imminent=you.poisoned() and you.poison_survival()<=math.max(2,math.floor(max*.15))
            or hp/max<=.22 and not you.feel_safe()
        if not imminent or known("potion of curing") or known("potion of heal wounds")
            or you.berserk() or you.paralysed() then return false end
        local verified=false
        for _,it in ipairs(items.inventory()) do
            if letter(it)==a.slot and not it.is_identified and it.class():lower():find("potion",1,true) then verified=true;break end
        end
        if not verified then return false end
        log("MILA_NEXT LAST_CHANCE unknown potion slot="..a.slot.." "..tostring(a.reason))
        local ok,err=pcall(crawl.process_keys,"q"..a.slot..string.char(27),true)
        crawl.flush_input()
        if not ok then log("MILA_NEXT LAST_CHANCE_ERROR "..tostring(err)) end
        if not you.turn_is_over() then return false end
    elseif a.kind=="discover_potion" then
        local hp,max=you.hp()
        if not you.feel_safe() or hp/max<.98 or you.poisoned() or you.confused() or you.berserk() or you.paralysed()
            or you.transform()~="" or you.teleporting() then return false end
        local verified=false
        for _,it in ipairs(items.inventory()) do
            if letter(it)==a.slot and norm(it)==a.name and not it.is_identified and it.quantity>=2
                and it.class():lower():find("potion",1,true) then verified=true;break end
        end
        if not verified then return false end
        discovery_attempted[a.name]=true
        log("MILA_NEXT PREPARATION duplicate potion "..a.name)
        local ok,err=pcall(crawl.process_keys,"q"..a.slot..string.char(27),true)
        crawl.flush_input()
        if not ok then log("MILA_NEXT DISCOVERY_ERROR "..tostring(err)) end
        if not you.turn_is_over() then return false end
    elseif a.kind=="discover" then
        local hp,max=you.hp()
        if not you.feel_safe() or hp/max<.98 or you.poisoned() or you.confused() or not (not you.silenced() and not you.berserk())
            or you.teleporting() then return false end
        local verified=false
        for _,it in ipairs(items.inventory()) do
            if letter(it)==a.slot and norm(it)==a.name and not it.is_identified
                and it.class():lower():find("scroll",1,true) then verified=true;break end
        end
        if not verified then return false end
        -- Cancel any accidental targeting/menu with Escape. Keep the
        -- cancellation permission scoped to this synchronous command.
        discovery_attempted[a.name]=true
        discovering_scroll=true
        local ok,err=pcall(crawl.process_keys,"r"..a.slot..string.char(27),true)
        discovering_scroll=false
        crawl.flush_input()
        if not ok then log("MILA_NEXT DISCOVERY_ERROR "..tostring(err)) end
        if not you.turn_is_over() then return false end
    elseif a.kind=="equip" or a.kind=="remove" then
        local it=gear_item(a)
        if it then
            local result
            if a.kind=="equip" then result=it.equip() else result=it.remove() end
            if not result then return false end
        else return false end
    elseif a.kind=="visit_shop" then crawl.sendkeys(">"..string.char(27))
    elseif a.kind=="buy" then
        shop_pending=true
        crawl.sendkeys(">/"..a.slot..string.char(13)..string.char(27))
    else error("unrecognized policy action") end
end
local function save_now()
    log("MILA_HYBRID SAVE_REQUEST turn="..you.turns())
    crawl.do_commands({"CMD_SAVE_GAME_NOW"})
end
local function tick(path_budget)
    if not crawl.game_started() or you.turn_is_over() then return end
    local turn=you.turns()
    if control and loadfile(root.."mila_bridge_"..control.."/stop.lua") then save_now(); return end
    check_ui_control()
    if not active then learning_pending={}; return end
    -- Explicit More prompts can otherwise block the ready hook at level-up.
    crawl.enable_more(false);crawl.more_autoclear(true)
    init_client()
    local level=you.where()
    if level~=last_level then
        log(string.format("MILA_NEXT LEVEL from=%s to=%s turn=%d",tostring(last_level),level,turn))
        mixed={history={},avoid={}}
        stair_planner={}
        local remembered=last_level==nil and c_persist and c_persist.mila_next
        explored=not not (remembered and remembered.turn==turn and remembered.level==level and remembered.explored)
        exploration_result=explored and remembered.exploration_result or nil
        if remembered and type(remembered.turn)=="number" and remembered.turn<=turn then
            if type(remembered.retreats)=="table" then retreats=remembered.retreats end
            if type(remembered.last_descent)=="table" then last_descent=remembered.last_descent end
            if remembered.turn==turn and remembered.level==level and type(remembered.nav)=="table" then
                nav=remembered.nav
                if type(remembered.mixed)=="table" then mixed=remembered.mixed end
            else reset_nav(false) end
        elseif last_kind=="up" and last_level then
            local quick=last_descent and last_descent.level==level and turn-last_descent.turn<=30
            local previous=retreats[level]
            retreats[level]=P.retreat_record(previous,turn,quick)
            local entry=view.feature_at(0,0)
            if entry:match("^stone_stairs_down") then
                retreats[level].return_entry=entry
            end
            if last_action and last_action.reason=="disconnected floor: alternate entry" then
                if entry:match("^stone_stairs_down") then
                    retreats[level].disconnected_entry=entry
                    log("MILA_NEXT DISCONNECTED_ENTRY avoid="..entry.." level="..level)
                end
            elseif previous then
                retreats[level].disconnected_entry=previous.disconnected_entry
            end
            reset_nav(true)
            log(string.format("MILA_NEXT STAIRS_RETREAT %s -> %s count=%d hold=%d avoid=%d",
                last_level,level,retreats[level].count,retreats[level].hold_until,retreats[level].blocked_until))
        else
            if last_kind=="down" and last_level then last_descent={level=last_level,turn=turn} end
            reset_nav(false)
        end
        note_visit()
        last_kind=nil;last_hp=nil;last_shop=nil;last_action=nil;failed={};pending_sinv=false;screen_waits=0;pursuit_steps=0;pursuit_damage=0;last_pursuit_turn=nil;recent_contact=nil;stalled_shots=0
    elseif turn~=last_turn then
        if last_kind=="move" and last_action and not you.confused() and not you.teleporting() then
            if last_action.destination and last_action.destination:match("^closed_.*door")
                and view.feature_at(last_action.dx,last_action.dy):match("^open_.*door") then
                -- The door opened in place; do not shift the coordinate frame.
            else nav.x=nav.x+last_action.dx;nav.y=nav.y+last_action.dy end
        elseif last_kind=="blink" or last_kind=="explore" or last_kind=="rest" and crawl.messages(1):lower():find("teleport",1,true)
            or you.confused() or you.teleporting() then reset_nav(false)
        end
        if last_kind=="blink" then mixed={history={},avoid={}} end
        note_visit()
    end
    if last_kind=="explore" and last_level==level then
        -- Only trust completion delivered by the immediately preceding explore.
        local result=P.exploration_result(crawl.messages(1))
        if result then
            explored=true
            exploration_result=result
            log("MILA_NEXT EXPLORE "..result.." level="..level)
        end
    end
    shop_pending=false
    if turn==last_turn and last_kind then
        if last_action then failed[signature(last_action)]=true end
        if last_kind=="explore" and explored then
            log("MILA_NEXT EXPLORE_FINISHED level="..level.." turn="..turn)
        else log("MILA_NEXT NO_PROGRESS "..last_kind) end
        if last_kind~="buy" and last_kind~="visit_shop" and last_kind~="equip" and last_kind~="remove" and last_kind~="read" and last_kind~="discover"
            and last_kind~="attack" and last_kind~="net" and last_kind~="wand" and last_kind~="discover_potion" and last_kind~="move" and last_kind~="up" and last_kind~="down"
            and not (last_kind=="explore" and explored) then
            log("MILA_NEXT RECOVERY no progress: "..last_kind)
        end
    else
        failed={}
        -- Count successful turn-consuming waits, not rejected attacks.
        if last_turn~=turn then
            screen_waits=last_kind=="wait" and screen_waits+1 or 0
        end
    end
    if last_turn~=turn then log("MILA_HYBRID TURN "..turn) end
    local s=observe(path_budget)
    if s.mesmerised and last_turn~=turn then log("MILA_NEXT MESMERISED turn="..turn) end
    learning_observe(s)
    local had_intent=qwen_intent~=nil
    qwen_intent=P.advance_retreat(qwen_intent,s)
    if s.retreat_loop and qwen_intent then
        qwen_intent=nil
        log("MILA_NEXT RETREAT_LOOP release stale Qwen intent turn="..s.turn)
    end
    s.qwen_retreat=qwen_intent~=nil
    s.advice_worsened=last_advice and P.advice_due(P.advice_state(s),last_advice)=="worsening"
    if had_intent and not qwen_intent then log("MILA_NEXT QWEN_RETREAT released level="..s.level.." turn="..s.turn) end
    if MILA_NEXT_TELEMETRY then
        local ok,state=pcall(snapshot,s)
        if ok then log("MILA_NEXT SNAPSHOT "..state) else log("MILA_NEXT TELEMETRY_ERROR "..tostring(state)) end
    end
    if c_persist then c_persist.mila_next={turn=turn,level=level,explored=explored,
        nav=nav,mixed=mixed,retreats=retreats,last_descent=last_descent,exploration_result=exploration_result} end
    if client and MILA_NEXT_PROBE and not probed then
        probed=true
        local seq=client:request(s.turn,s.hp,s.max_hp,"probe",{0})
        for i=1,80 do
            local selected,status=client:poll(you.turns())
            if status~="pending" then
                log(string.format("MILA_HYBRID ADVICE shadow %s %s turn=%d seq=%d",status,tostring(selected),s.turn,seq))
                break
            end
            crawl.delay(40)
        end
        client.pending=nil
    end
    local a,choices=P.decide(s)
    -- If the ring had to be removed first, finish the swap on the next
    -- observation (unless an emergency takes priority).
    if pending_sinv and s.sinv_ring and s.sinv_ring_open and s.hp/s.max_hp>=.60
        and not s.confused and not s.petrifying and not s.immobile then
        a,choices={kind="equip",slot=s.sinv_ring,gear_name=s.sinv_ring_name,gear_type="ring"},nil
    end
    if a.kind=="remove" and a.reason=="see invisible swap" then pending_sinv=true end
    if s.see_invisible or not s.sinv_ring then pending_sinv=false end
    if not s.qwen_retreat and not s.recent_contact then
        local maintenance=upkeep(s)
        if maintenance then a,choices=maintenance,nil
        else
            local purchase=shop_action(s)
            if purchase then a,choices=purchase,nil end
        end
    end
    local trace
    if choices then a,trace=advise(s,a,choices) end
    if failed[signature(a)] and not (a.kind=="explore" and explored) then
        -- An action already rejected in the exact same game turn cannot
        -- be retried indefinitely. Continue with safe exploration if possible.
        if s.safe and #s.enemies==0 and not s.invisible and not s.recent_contact and not s.qwen_retreat and s.hp/s.max_hp>=.98 and a.kind~="explore" and not s.explored and not failed["explore:::"] then
            a={kind="explore"}
        else a={kind="pause",reason="repeat rejected: "..a.kind} end
    end
    if a.kind=="pause" then
        log("MILA_NEXT RECOVERY "..tostring(a.reason))
        a=P.fallback(s)
    end
    if failed[signature(a)] then a={kind="wait",reason="rejected fallback"} end
    if a.kind=="read" or a.kind=="drink" or a.kind=="blink" then a.consumable=s.consumables[(a.kind=="blink" and "read" or a.kind)..":"..tostring(a.slot)] end
    last_poisoned=s.poisoned
    if control and loadfile(root.."mila_bridge_"..control.."/stop.lua") then save_now(); return end
    last_turn,last_hp,last_level,last_kind=turn,s.hp,level,a.kind
    last_action=a
    if a.kind=="attack" or a.kind=="wand" then
        for _,m in ipairs(s.enemies) do
            if m.x==a.x and m.y==a.y then a.target_name=m.name;a.target_wounds=m.wounds;break end
        end
    end
    if a.kind=="move" then
        a.destination=s.grid(a.dx,a.dy).feature
        if a.navigation and s.nav_edge_ok then
            log(string.format("MILA_NEXT NAV_ALTERNATIVE level=%s turn=%d pos=%d,%d step=%d,%d reason=%s",level,turn,nav.x,nav.y,a.dx,a.dy,tostring(a.reason)))
        end
    end
    if a.kind=="pause" or (a.kind=="wait" and s.butterfly_screen>0) then
        local enemies={}
        for _,m in ipairs(s.enemies) do
            enemies[#enemies+1]=string.format("%s@%d,%d/range=%s/threat=%s",m.name,m.x,m.y,tostring(m.range),tostring(m.threat))
        end
        log(string.format("MILA_NEXT THREAT hp=%d/%d screen=%d waits=%d enemies=%s invisible=%s reason=%s",
            s.hp,s.max_hp,s.butterfly_screen,s.screen_waits,table.concat(enemies,";"),
            tostring(s.invisible),tostring(a.reason)))
    end
    log("MILA_NEXT ACTION "..a.kind.." turn="..turn..(a.reason and " reason="..a.reason or ""))
    if not MILA_NEXT_FAST then crawl.delay(100) end
    if trace then
        local found=false
        for _,c in pairs(trace.candidates) do if signature(c)==signature(a) then found=true;break end end
        if not found then last_learning_sample=s.turn-12;trace=nil end
    end
    trace=trace or learning_lua_trace(s,a,choices)
    local prep=a.kind=="discover" or a.kind=="discover_potion" or a.kind=="read" and
        (a.slot==s.identify or a.slot==s.acquirement or a.slot==s.brand_weapon)
    local before=(s.cure and 1 or 0)+(s.heal and 1 or 0)+(s.blink and 1 or 0)+(s.teleport and 1 or 0)
    local result=execute(a)
    if result~=false and a.consumable=="scroll of fog" then last_fog_turn=s.turn end
    if prep then
        local after=(known("potion of curing") and 1 or 0)+(known("potion of heal wounds") and 1 or 0)
            +(known("scroll of blinking") and 1 or 0)+(known("scroll of teleportation") and 1 or 0)
        log(string.format("MILA_HYBRID PREP turn=%d kind=%s result=%s before=%d after=%d",s.turn,a.kind,result==false and "rejected" or "queued",before,after))
    end
    if trace then learning_action(trace,s,a,result) end
    return result
end
function ready()
    -- A direct native command which returns false queues no keyboard input.
    -- Re-evaluate immediately or Crawl would wait forever for a human key.
    local path_budget={left=220}
    for _=1,5 do
        local ok,result=pcall(tick,path_budget)
        if not ok then
            log("MILA_HYBRID ERROR "..tostring(result));pause("API/policy error");return
        end
        if result~=false then return end
    end
    log("MILA_NEXT RECOVERY five rejected actions"); crawl.sendkeys(".")
end
