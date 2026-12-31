-- Lua-side mailbox: never invoke the chunk returned by loadfile.
-- No global modifications, game actions, sleep, input or network access.
local M = {}
local reasons = {probe=true, stuck=true, gear=true, tactic=true, damage=true, crowd=true, arrival=true, retreat=true, emergency=true, petrify=true}
local function integer(v, lo, hi)
    return type(v) == "number" and v == math.floor(v) and v >= lo and v <= hi
end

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

function M.new(run, max_polls)
    assert(type(run) == "string" and #run == 16 and run:match("^[0-9a-f]+$"))
    assert(integer(max_polls, 1, 200))
    local client = {run=run, seq=0, pending=nil, max_polls=max_polls}
    function client:request(turn, hp, max_hp, reason, candidates, state)
        if self.pending then return nil, "busy" end
        assert(integer(turn, 0, 2147483647))
        assert(integer(hp, 1, 99999) and integer(max_hp, hp, 99999))
        assert(reasons[reason])
        assert(type(candidates) == "table" and #candidates >= 1 and #candidates <= 5)
        local seen, encoded, allowed = {}, {}, {}
        for i, id in ipairs(candidates) do
            assert(integer(id, 0, reason=="emergency" and 9 or 6) and not seen[id])
            seen[id] = true
            encoded[i], allowed[i] = tostring(id), id
        end
        self.seq = self.seq + 1
        assert(self.seq <= 2147483647)
        self.pending = {seq=self.seq, turn=turn, allowed=allowed, polls=0}
        local line = string.format("MILA_BRIDGE/1 REQUEST %s %d %d %d %d %s %s",
                     self.run, self.seq, turn, hp, max_hp, reason, table.concat(encoded, ","))
        if state and type(state.level) == "string" and #state.level <= 19
                and (state.level:match("^[A-Za-z][A-Za-z0-9_]*$") or
                     state.level:match("^[A-Za-z][A-Za-z0-9_]*:%d%d?$"))
                and integer(state.xl,1,27) and integer(state.enemies,0,999)
                and type(state.danger) == "boolean" then
            line = line:gsub("BRIDGE/1","BRIDGE/2",1)
                .. string.format(" %s %d %d %d",state.level,state.xl,state.enemies,state.danger and 1 or 0)
        end
        if state and state.details then
            local d=state.details
            assert(line:find("BRIDGE/2",1,true))
            local function token(v)
                assert(type(v)=="string" and #v>=1 and #v<=24 and v:match("^[a-z0-9_]+$"))
                return v
            end
            local function plus(v)
                if v==nil then return "na" end
                assert(integer(v,-99,99));return tostring(v)
            end
            assert(integer(d.base_damage,0,99) and integer(d.alternative_base_damage,0,99))
            assert(integer(d.near,0,state.enemies) and integer(d.ranged,0,state.enemies))
            assert(integer(d.recent_hp_loss,0,99999) and integer(d.retreats,0,99))
            for _,k in ipairs({"heal_wounds","blinking","teleportation","iceblast_charges"}) do
                assert(integer(d[k],0,999))
            end
            for _,k in ipairs({"weak_gear","heroism_available","finesse_available"}) do
                assert(type(d[k])=="boolean")
            end
            line=line:gsub("BRIDGE/2","BRIDGE/3",1)..string.format(
                " %s %s %s %d %s %s %s %d %d %d %d %d %d %d %d %d %d %d %d",
                token(d.weapon),token(d.brand),plus(d.plus),d.base_damage,
                token(d.alternative),token(d.alternative_brand),plus(d.alternative_plus),d.alternative_base_damage,
                d.near,d.ranged,d.recent_hp_loss,d.retreats,d.weak_gear and 1 or 0,
                d.heal_wounds,d.blinking,d.teleportation,d.iceblast_charges,
                d.heroism_available and 1 or 0,d.finesse_available and 1 or 0)
        end
        if reason=="emergency" then
            assert(state and state.escape and not state.details and line:find("BRIDGE/2",1,true))
            local e=state.escape
            local dirs={n=true,ne=true,e=true,se=true,s=true,sw=true,w=true,nw=true,none=true}
            assert(type(e.stair_here)=="boolean" and dirs[e.route_direction] and dirs[e.alternate_direction])
            assert(integer(e.route_distance,0,9999) and integer(e.route_risk,0,9999)
                and integer(e.alternate_risk,0,9999))
            assert(seen[0] and not not seen[7]==e.stair_here
                and not not seen[8]==(e.route_direction~="none")
                and not not seen[9]==(e.alternate_direction~="none"))
            for id in pairs(seen) do assert(id==0 or id>=7) end
            line=line:gsub("BRIDGE/2","BRIDGE/4",1)..string.format(" %d %s %d %d %s %d",
                e.stair_here and 1 or 0,e.route_direction,e.route_distance,e.route_risk,
                e.alternate_direction,e.alternate_risk)
        end
        crawl.stderr(line)
        return self.seq
    end

    function client:request_v5(turn,hp,max_hp,reason,candidates,state,observe_only)
        if self.pending then return nil,"busy" end
        local seen={}
        for _,id in ipairs(candidates) do
            assert(integer(id,0,46) and not seen[id]);seen[id]=true
        end
        assert(seen[0] and #candidates<=16)
        self.seq=self.seq+1
        local line=(observe_only and "MILA_LEARN/5 REQUEST " or "MILA_BRIDGE/5 REQUEST ")..json({run=self.run,seq=self.seq,turn=turn,hp=hp,max_hp=max_hp,
            reason=reason,candidates=candidates,level=state.level,xl=state.xl,visible_enemies=state.enemies,
            danger=state.danger,context=state.context})
        assert(#line<=18000)
        if not observe_only then self.pending={seq=self.seq,turn=turn,allowed=candidates,polls=0} end
        crawl.stderr(line)
        return self.seq
    end

    function client:poll(current_turn)
        local p = self.pending
        if not p then return nil, "idle" end
        if current_turn ~= p.turn then
            self.pending = nil
            return nil, "stale", p.seq
        end
        p.polls = p.polls + 1
        local chosen = nil
        for _,id in ipairs(p.allowed) do
            local filename = string.format("mila_bridge_%s/reply_%d_%d_%d.lua",
                                           self.run,p.seq,p.turn,id)
            -- Compile-only: never run the chunk, even if it is valid Lua.
            local ok, chunk = pcall(loadfile,filename)
            if ok and type(chunk) == "function" then
                if chosen ~= nil then
                    self.pending = nil
                    return nil,"ambiguous",p.seq
                end
                chosen = id
            end
        end
        if chosen ~= nil then
            self.pending = nil
            return chosen,"received",p.seq
        end
        if p.polls >= self.max_polls then
            self.pending = nil
            return nil,"timeout",p.seq
        end
        return nil,"pending"
    end
    return client
end
return M
