-- MOVESETS ADVANCE (src/Movesets.lua, src/MovesetData.lua): the generated
-- data's shape and rules, and apply() into stand-in registries.  What the
-- engine answers in a real game is the driver's job
-- (tests/drivers/movesets.lua).
package.path = "./?.lua;" .. package.path
local Movesets = require("adv_movesets.src.Movesets")
local data = require("adv_movesets.src.MovesetData")
local Patch = require("adv_movesets.src.shared.Patch")

local failures, checks = 0, 0
local function check(ok, msg)
  checks = checks + 1
  if not ok then failures = failures + 1; print("FAIL " .. msg) end
end

-- The data: 386 species, levels 1..65 in order, no move twice.
local count = 0
for name, list in pairs(data.levels) do
  count = count + 1
  check(#list > 0 and #list <= 20, name .. ": 1 to 20 rows, what the relearner reads")
  local last, seen = 1, {}
  for _, row in ipairs(list) do
    check(type(row[1]) == "number" and row[1] >= 1 and row[1] <= 65,
      name .. ": level 1..65 for " .. tostring(row[2]))
    check(row[1] >= last, name .. ": levels in order at " .. tostring(row[2]))
    last = row[1]
    check(not seen[row[2]], name .. ": " .. tostring(row[2]) .. " once")
    seen[row[2]] = true
  end
end
check(count == 386, "386 species: " .. count)
for _, key in ipairs({ "tm", "tutor", "egg" }) do
  for name, moves in pairs(data[key]) do
    check(data.levels[name] ~= nil, key .. ": " .. name .. " is a species")
    local seen = {}
    for _, move in ipairs(moves) do
      check(not seen[move], key .. ": " .. name .. " " .. move .. " once")
      seen[move] = true
    end
  end
end
-- Samples the rules promise (tools/learnsets.py).
local function has(list, move)
  for _, row in ipairs(list) do if row[2] == move then return row[1] end end
end
check(has(data.levels.PLUSLE, "SPARK"), "Plusle keeps Spark (own-type attack the new list dropped)")
check(has(data.levels.GYARADOS, "BITE") == 20, "Gyarados learns Bite on evolving, at 20")
check(has(data.levels.BULBASAUR, "TACKLE") == 1, "Bulbasaur starts with Tackle")
check(data.levels.DITTO[1][2] == "TRANSFORM" and #data.levels.DITTO == 1, "Ditto only Transform")
-- No starter has an attack of its own type at level 5, the first rival's.
local STARTERS = {
  BULBASAUR = "VINE_WHIP", CHARMANDER = "EMBER", SQUIRTLE = "WATER_GUN",
  CHIKORITA = "RAZOR_LEAF", CYNDAQUIL = "EMBER", TOTODILE = "AQUA_JET",
  TREECKO = "ABSORB", TORCHIC = "EMBER", MUDKIP = "WATER_GUN",
}
for name, attack in pairs(STARTERS) do
  check((has(data.levels[name], attack) or 0) >= 6, name .. ": " .. attack .. " from level 6")
  for _, row in ipairs(data.levels[name]) do
    if row[1] < 6 then
      check(({ TACKLE = 1, SCRATCH = 1, POUND = 1, GROWL = 1, LEER = 1, TAIL_WHIP = 1 })[row[2]],
        name .. ": " .. row[2] .. " before level 6")
    end
  end
end

-- split and union.
local first, rest = Movesets.split({ { 1, "A" }, { 1, "B" }, { 5, "C" } })
check(#first == 2 and first[2] == "B" and #rest == 1 and rest[1].level == 5 and rest[1].move == "C",
  "split: level 1 apart, the rest as registry rows")
local u = Movesets.union({ "A", "B" }, { "B", "C" })
check(#u == 3 and u[1] == "A" and u[3] == "C", "union keeps order, no repeats")

-- apply() into stand-in registries.
local function registry(seed)
  local r = { rows = seed }
  function r:get(id) return self.rows[id] end
  function r:patch(id, v) for k, x in pairs(v) do self.rows[id][k] = x end end
  return r
end
local content = {
  pokemon = registry({
    AAA = { index = 1, tmhm = { "T1" }, eggMoves = { "E1" }, learnset = {}, level1Moves = {} },
    BBB = { index = 2, tmhm = {}, learnset = {}, level1Moves = {} },
  }),
  moves = registry({ M1 = {}, M2 = {}, T1 = {}, T2 = {}, E1 = {}, E2 = {}, U1 = {} }),
}
local fake = {
  levels = { AAA = { { 1, "M1" }, { 7, "M2" }, { 9, "GONE" } }, BBB = { { 1, "M1" } }, CCC = { { 1, "M1" } } },
  tm = { AAA = { "T2", "T1" } },
  tutor = { AAA = { "U1", "GONE" } },
  egg = { AAA = { "E2" } },
}
local missing, tutors = Movesets.apply(content, fake)
local a = content.pokemon:get("AAA")
check(#a.level1Moves == 1 and a.level1Moves[1] == "M1", "level 1 moves")
check(#a.learnset == 1 and a.learnset[1].move == "M2" and a.learnset[1].level == 7,
  "learnset without the move the game lacks")
check(#a.tmhm == 2 and a.tmhm[1] == "T1" and a.tmhm[2] == "T2", "TM/HM added to the ROM's")
check(#a.eggMoves == 2 and a.eggMoves[2] == "E2", "egg moves added to the ROM's")
check(tutors[1] and tutors[1].U1 and not tutors[1].GONE, "tutor set by engine number")
local miss = table.concat(missing, " ")
check(miss:find("CCC") and miss:find("GONE"), "absent species and moves reported: " .. miss)

-- A new move left out goes without a word.
local quiet = Movesets.apply(content, fake, function(move) return move == "GONE" end)
check(not table.concat(quiet, " "):find("GONE"), "a hidden move is not reported")

-- install(): the tutor check asks the ROM first, then the new set.
local MoveLearn = {
  tutorMove = function(t) return ({ [0] = 100, [1] = 101 })[t] end,
  canLearnTutorMove = function(species, tutor) return species == 2 and tutor == 0 end,
}
Movesets.install({
  MoveLearn = MoveLearn, Patch = Patch, tutors = tutors,
  moveName = function(n) return ({ [100] = "X", [101] = "U1" })[n] end,
})
check(MoveLearn.canLearnTutorMove(2, 0), "ROM tutor kept")
check(MoveLearn.canLearnTutorMove(1, 1), "new tutor move")
check(not MoveLearn.canLearnTutorMove(1, 0), "no tutor move it was not given")
check(not MoveLearn.canLearnTutorMove(3, 1), "a species without new tutor moves")

print(("%d/%d checks passed"):format(checks - failures, checks))
os.exit(failures == 0 and 0 or 1)
