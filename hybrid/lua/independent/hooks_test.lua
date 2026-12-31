-- Minimal native callback harness; does not launch a character or use saves.
local function hooks(active)
    local printed={}
    local env=setmetatable({
        MILA_NEXT_AUTO=active,
        loadfile=function(path)
            if path=="rc/mila_policy.lua" then return loadfile("lua/independent/policy.lua") end
            if path=="rc/mila_telemetry.lua" then return loadfile("lua/independent/telemetry.lua") end
            error("unexpected load: "..path)
        end,
        add_autopickup_func=function() end,
        af_hp_is_low=function() return true end,
        crawl={stderr=function(msg) printed[#printed+1]=msg end,game_started=function() return true end}
    },{__index=_G})
    assert(loadfile("lua/independent/game.lua","t",env))()
    return env,printed
end
local live,log=hooks(true)
assert(live.choose_stat_gain()=="d")
assert(log[#log]=="MILA_NEXT STAT_GAIN dexterity")
assert(live.auto_experience()==true)
assert(live.c_answer_prompt("Save game and exit?")==true)
assert(live.c_answer_prompt("Are you sure you want to leave the Dungeon?")==false)
assert(live.c_answer_prompt("Really fire at your butterfly?")==false)
assert(live.c_answer_prompt(nil)==false)
assert(live.af_hp_is_low()==true,"manual native HP guard preserved")
local paused=hooks(false)
assert(paused.choose_stat_gain()=="")
assert(paused.auto_experience()==false)
assert(paused.c_answer_prompt("Really quaff the potion of mutation?")==nil)
assert(paused.af_hp_is_low()==true)
print("PASS 12 independent native callback assertions")

local shortbow={name=function()return "+0 shortbow" end,is_identified=true,is_ranged=true,damage=9,delay=13}
local longbow={name=function()return "+5 longbow" end,is_identified=true,is_ranged=true,damage=15,delay=17}
local gold={name=function()return "1000 gold pieces" end,class=function()return "Gold" end}
live.items={equipped_at=function()return shortbow end,inventory=function()return {shortbow} end,
    acquirement_items=function()return {gold,longbow} end}
assert(live.c_choose_acquirement()==2,"acquirement chooses stronger ranged weapon")
live.items.inventory=function()return {shortbow,longbow} end
assert(live.c_choose_acquirement()==1,"already-owned weapon: choose gold over redundant ranged option")
assert(paused.c_choose_acquirement()==0,"no autonomous acquirement while paused")
print("PASS 3 acquirement callback assertions")
