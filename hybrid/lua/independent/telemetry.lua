-- Read-only observation of the public Lua API; no actions.
local function json(v)
    local t=type(v)
    if t=="string" then
        local escaped=v:gsub('[%z\1-\31\\"]',function(c)
            if c=='"' then return '\\"' end
            if c=='\\' then return '\\\\' end
            return string.format("\\u%04x",string.byte(c))
        end)
        return '"'..escaped..'"'
    elseif t=="boolean" then return tostring(v)
    elseif t=="number" then
        assert(v==v and v~=math.huge and v~=-math.huge)
        -- Crawl inherits LC_NUMERIC from the desktop; JSON always uses dot.
        return (tostring(v):gsub(",","."))
    elseif t=="nil" then return "null"
    elseif t=="table" then
        local parts={}
        if #v>0 then
            for i,x in ipairs(v) do parts[i]=json(x) end
            return "["..table.concat(parts,",").."]"
        end
        for k,x in pairs(v) do parts[#parts+1]=json(k)..":"..json(x) end
        return "{"..table.concat(parts,",").."}"
    end
    error("unsupported JSON")
end

return function(s)
    local inventory={}
    for _,it in ipairs(items.inventory()) do
        inventory[#inventory+1]={letter=items.index_to_letter(it.slot),name=tostring(it.name()),
            quantity=it.quantity or 1,equipped=not not it.equipped}
    end
    local mp,maxmp=you.mp()
    local snapshot={name=you.name(),species=you.species(),god=you.god(),turn=s.turn,level=s.level,xl=s.xl,
        hp=s.hp,max_hp=s.max_hp,mp=mp,max_mp=maxmp,ac=you.ac(),ev=you.ev(),sh=you.sh(),
        strength=you.strength(),intelligence=you.intelligence(),dexterity=you.dexterity(),
        gold=you.gold(),status=you.status(),safe=s.safe,visible_enemies=#s.enemies+(s.contained or 0),active_enemies=#s.enemies,contained_enemies=s.contained or 0,
        inventory=inventory,messages=crawl.messages(18)}
    return json(snapshot)
end
