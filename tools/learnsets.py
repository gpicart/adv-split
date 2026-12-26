#!/usr/bin/env python3
"""Build adv_movesets' level-up lists from the later games (MOVESETS ADVANCE).

Inputs:
  --pokeapi DIR   PokeAPI CSVs (pokemon_moves.csv, moves.csv), from
                  https://github.com/PokeAPI/pokeapi data/v2/csv
  --new-ids FILE  adv_movesets/src/newmoves/Ids.lua, the new moves
  --new-rows FILE tools/learnsets/newmoves.tsv, who else learns them
  --dump FILE...  what tools/learnsets/adv_dump prints on each ROM, Emerald
                  first, then FireRed (tools/learnsets.sh runs it)
Outputs:
  --out FILE      adv_movesets/src/data/learnsets.lua
  --report FILE   docs/dev/learnsets.md, the review table

Rules (docs/dev/moves-plan.md, PR 8):
  1. The list is the newest game that has the species: Scarlet/Violet, else
     Sword/Shield, else Brilliant Diamond/Shining Pearl. Only moves 1-354
     (the moves the Gen 3 games have) and adv_movesets' new moves are kept.
  2. Levels follow the Gen 3 pace of the species: the new level times the
     median of ROM level / new level over the moves both lists teach
     (between 0.8 and 2). A species with no shared move takes the median
     pace of all. A move learned "on evolution" (level 0) is learned at
     the evolution level.
  3. Nothing is learned after level 65.
  4. At most 20 moves, what the engine's move relearner reads: the weakest
     old moves of the lowest levels give way.
  5. --keep: what happens to a move the ROM's list has and the new one
     dropped (often for a Gen 4+ move Gen 3 lacks). "stab" (default) keeps
     the damaging moves of the species' own type, at the ROM's level;
     "none" keeps nothing; "all" keeps every one.
  6. A strong new move is not learned early: NEW_FLOOR gives the lowest
     level by power (a move learned on evolving keeps its level).
  7. A starter learns no attack of its own type before STARTER_FLOOR, so
     the first rival, at level 5, has none either.
"""
import argparse
import csv
import collections
import os
import re

NEWEST = [27, 26, 25, 22, 21, 20, 23]  # SV (+DLC), SwSh (+DLC), BDSP
MAX_LEVEL = 65
MAX_ROWS = 20  # MAX_LEVEL_UP_MOVES in the engine's move_learn.lua
PACE_MIN = 0.8
PACE_MAX = 2.0
LAST_MOVE = 354
NEW_FLOOR = [(120, 45), (100, 38), (90, 32), (80, 28)]  # power, level
STARTERS = {1, 4, 7, 152, 155, 158, 252, 255, 258}  # Pokedex numbers
STARTER_FLOOR = 6
STARTER_TYPES = {"4": "POISON", "10": "FIRE", "11": "WATER",
                 "12": "GRASS"}  # moves.csv type_id


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def read_dump(path):
    """The lines tools/learnsets/adv_dump prints: MV (moves) and LS
    (species: dex, name, learnset, level-1 moves, evolutions, types, TM/HM
    moves, egg moves, tutor moves)."""
    rom, names, info = {}, {}, {}
    with open(path) as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if parts[0] == "MV":
                move_id, name, kind, power = parts[1:5]
                names[int(move_id)] = name
                info[name] = {"id": int(move_id), "type": kind,
                              "power": int(power or 0)}
            elif parts[0] == "LS":
                parts += [""] * (11 - len(parts))
                (dex, name, learn, first, evos, types, tmhm, eggs,
                 tutors) = parts[1:10]
                learnset = []
                for item in learn.split():
                    level, move = item.split(":")
                    learnset.append((int(level), move))
                evolutions = []
                for evo in filter(None, evos.split(";")):
                    evolutions.append(dict(kv.split("=", 1)
                                           for kv in evo.split(",")))
                rom[int(dex)] = {
                    "name": name, "learnset": learnset,
                    "first": first.split(), "evolutions": evolutions,
                    "types": types.split(), "tmhm": tmhm.split(),
                    "eggs": eggs.split(), "tutors": tutors.split(),
                }
    return rom, names, info


def read_new_moves(ids_path, moves_csv):
    """name -> {"id": PokeAPI id or None, "power", "type"} of the new
    moves; the type only among STARTER_TYPES."""
    with open(ids_path) as f:
        body = f.read().split("Ids.LIST = {")[1].split("\n}")[0]
    known = {r["identifier"].upper().replace("-", "_"): r for r in moves_csv}
    out = {}
    for name in re.findall(r'"(\w+)"', body):
        row = known.get(name, {})
        out[name] = {"id": int(row["id"]) if row else None,
                     "power": int(row.get("power") or 0),
                     "type": STARTER_TYPES.get(row.get("type_id"))}
    return out


def read_new_rows(path):
    """species name -> {move: level}."""
    out = collections.defaultdict(dict)
    with open(path) as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                name, level, move, _ = line.rstrip("\n").split("\t")
                level = min(int(level), out[name].get(move, MAX_LEVEL))
                out[name][move] = level
    return out


LEVEL_UP, EGG, TUTOR, MACHINE = 1, 2, 3, 4


def newest_lists(rows):
    """dex -> (group, {method: [(level, move id)]}) for the newest group
    that has the species' level-up list."""
    by_mon = collections.defaultdict(
        lambda: collections.defaultdict(lambda: collections.defaultdict(list)))
    for r in rows:
        mon = int(r["pokemon_id"])
        group = int(r["version_group_id"])
        if mon > 386 or group not in NEWEST:
            continue
        method = int(r["pokemon_move_method_id"])
        by_mon[mon][group][method].append((int(r["level"]),
                                           int(r["move_id"])))
    out = {}
    for mon, groups in by_mon.items():
        for group in NEWEST:
            if groups.get(group, {}).get(LEVEL_UP):
                out[mon] = (group, groups[group])
                break
    return out


def evolution_levels(rom):
    """dex -> the level its pre-evolution evolves into it (level methods)."""
    by_name = {row["name"]: dex for dex, row in rom.items()}
    levels = {}
    for row in rom.values():
        for evo in row["evolutions"]:
            target = by_name.get(evo.get("species"))
            level = int(evo.get("level") or evo.get("param") or 0)
            if target and evo.get("method", "").startswith("LEVEL") and level:
                levels[target] = level
    return levels


def median(values):
    values = sorted(values)
    n = len(values)
    if n == 0:
        return None
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2


def pace(best, rom_level):
    """The species' Gen 3 pace: median of ROM level / new level over the
    moves both lists teach after level 1, kept between PACE_MIN and
    PACE_MAX."""
    ratios = [rom_level[m] / lv for m, lv in best.items()
              if m in rom_level and lv > 1 and rom_level[m] > 1]
    k = median(ratios)
    if k is None:
        return None
    return min(max(k, PACE_MIN), PACE_MAX)


def kept(row, best, info, mode):
    """The ROM moves the new list dropped that --keep brings back."""
    out = {}
    if mode == "none":
        return out
    for level, move in [(1, m) for m in row["first"]] + row["learnset"]:
        if move in best or move in out:
            continue
        data = info.get(move, {})
        if mode == "all" or (data.get("power", 0) > 0
                             and data.get("type") in row["types"]):
            out[move] = level
    return out


def newest_moves(rows, names, new_by_id, evo):
    """{move: level in the newest game} of the moves this mod's games have."""
    best = {}
    for level, move in rows:
        name = new_by_id.get(move) if move > LAST_MOVE else names.get(move)
        if not name:
            continue
        level = level or evo or 1
        if name not in best or level < best[name]:
            best[name] = level
    return best


def floor_of(power):
    return next((lv for least, lv in NEW_FLOOR if power >= least), 1)


def fitted(best, k, evo, new):
    """[(level, level in the newest game, move)] at the species' pace."""
    moves = []
    for move, level in best.items():
        fit = level if level <= 1 or level == evo else round(level * k)
        if move in new and level != evo:
            fit = max(fit, floor_of(new[move]["power"]))
        moves.append((min(max(fit, 1), MAX_LEVEL), level, move))
    return moves


def starter_floor(moves, types, info, new):
    """A starter's rows, no attack of its own type before STARTER_FLOOR."""
    def own_attack(move):
        data = info.get(move) or new[move]
        return data["power"] > 0 and data["type"] in types
    return [(max(fit, STARTER_FLOOR) if own_attack(move) else fit, level,
             move) for fit, level, move in moves]


def trimmed(moves, info):
    """At most MAX_ROWS rows, in level order.  Among the old moves of the
    lowest half, the weakest go first, then the earliest."""
    moves = sorted(moves, key=lambda m: (m[0], m[1]))
    while len(moves) > MAX_ROWS:
        half = [m for m in moves[:len(moves) // 2] if m[2] in info]
        moves.remove(min(half, key=lambda m: (info[m[2]]["power"] >= 60, m[0],
                                              moves.index(m))))
    return moves


def rom_levels(row):
    levels = {}
    for level, move in row["learnset"]:
        levels.setdefault(move, level)
    for move in row["first"]:
        levels.setdefault(move, 1)
    return levels


def build(rom, names, info, newest, evo_level, mode, new, new_rows):
    new_by_id = {data["id"]: name for name, data in new.items()}
    lists, paces = {}, {}
    for dex in sorted(rom):
        group, methods = newest[dex]
        lists[dex] = newest_moves(methods[LEVEL_UP], names, new_by_id,
                                  evo_level.get(dex))
        paces[dex] = pace(lists[dex], rom_levels(rom[dex]))
    default = median([k for k in paces.values() if k])
    out = {}
    for dex, best in lists.items():
        row, evo = rom[dex], evo_level.get(dex)
        k = paces[dex] or default
        moves = fitted(best, k, evo, new)
        for move, level in kept(row, best, info, mode).items():
            moves.append((min(level, MAX_LEVEL), level, move))
        extra = {m: lv for m, lv in new_rows.get(row["name"], {}).items()
                 if m not in best}
        moves += fitted(extra, 1, evo, new)
        if dex in STARTERS:
            moves = starter_floor(moves, row["types"], info, new)
        moves = trimmed(moves, info)
        out[dex] = {"name": row["name"], "group": newest[dex][0], "pace": k,
                    "moves": [(lv, m) for lv, _, m in moves]}
    return out


def teachables(roms, names, newest):
    """What each species gains by TM/HM, tutor and egg: the newest game's
    machine and tutor moves among the Gen 3 games' TM, HM and tutor moves,
    and its egg moves among moves 1-354; never what the ROMs already give."""
    machine, tutor = set(), set()
    for rom in roms:
        for row in rom.values():
            machine.update(row["tmhm"])
            tutor.update(row["tutors"])
    out = {}
    for dex in sorted(roms[0]):
        _, methods = newest[dex]
        have_teach, have_egg = set(), set()
        for rom in roms:
            have_teach.update(rom[dex]["tmhm"], rom[dex]["tutors"])
            have_egg.update(rom[dex]["eggs"])
        modern = {names[m] for _, m in methods.get(MACHINE, []) +
                  methods.get(TUTOR, []) if m in names}
        eggs = {names[m] for _, m in methods.get(EGG, []) if m in names}
        out[dex] = {
            "tm": sorted((modern & machine) - have_teach),
            "tutor": sorted((modern & tutor) - machine - have_teach),
            "egg": sorted(eggs - have_egg),
        }
    return out


GROUP_NAME = {27: "SV", 26: "SV", 25: "SV", 22: "SwSh", 21: "SwSh",
              20: "SwSh", 23: "BDSP"}


def wrap(items, indent):
    lines, line = [], indent
    for item in items:
        if len(line) + len(item) + 2 > 78 and line.strip():
            lines.append(line.rstrip())
            line = indent
        line += item + ", "
    if line.strip():
        lines.append(line.rstrip())
    return lines


def write_lua(path, data, teach):
    lines = [
        "-- Generated by tools/learnsets.py; do not edit by hand.",
        "-- MOVESETS ADVANCE.  levels: species -> {{level, MOVE}}, the whole",
        "-- level-up list (level 1 moves first), source game in the comment.",
        "-- tm, tutor, egg: species -> moves ADDED to what the ROM gives.",
        "return {",
        "  levels = {",
    ]
    for dex in sorted(data):
        row = data[dex]
        lines.append("    %s = { -- %d, %s" % (row["name"], dex,
                                                GROUP_NAME[row["group"]]))
        lines += wrap(['{%d, "%s"}' % (lv, m) for lv, m in row["moves"]],
                      "      ")
        lines.append("    },")
    lines.append("  },")
    for key in ("tm", "tutor", "egg"):
        lines.append("  %s = {" % key)
        for dex in sorted(teach):
            moves = teach[dex][key]
            if not moves:
                continue
            head = "    %s = { " % data[dex]["name"]
            body = ", ".join('"%s"' % m for m in moves) + " },"
            if len(head) + len(body) <= 78:
                lines.append(head + body)
            else:
                lines.append(head.rstrip())
                lines += wrap(['"%s"' % m for m in moves], "      ")
                lines.append("    },")
        lines.append("  },")
    lines.append("}")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def pretty(move):
    return move.replace("_", " ").title()


def write_report(path, rom, data, teach, new_ids):
    lines = [
        "# MOVESETS ADVANCE: what each species learns",
        "",
        "Generated by `tools/learnsets.py` (rules in its header and in",
        "docs/dev/moves-plan.md, PR 8). Per species: the game the level-up",
        "list comes from, the level-up moves it gains and loses against the",
        "ROM, the new list, and the moves it gains by TM/HM, tutor and egg",
        "(it never loses any of those). Moves of the later games (NEW MOVES)",
        "are in bold.",
        "",
    ]
    totals = collections.Counter()
    rows = []
    for dex in sorted(data):
        row = data[dex]
        old = {m for _, m in rom[dex]["learnset"]} | set(rom[dex]["first"])
        new = {m for _, m in row["moves"]}
        totals["adds"] += len(new - old)
        totals["drops"] += len(old - new)
        for key in ("tm", "tutor", "egg"):
            totals[key] += len(teach[dex][key])

        def show(move):
            return "**%s**" % pretty(move) if move in new_ids else pretty(move)

        def names(moves):
            return ", ".join(show(m) for m in sorted(moves)) or "-"
        full = ", ".join("%d %s" % (lv, show(m)) for lv, m in row["moves"])
        rows.append("| %d | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            dex, row["name"].title(), GROUP_NAME[row["group"]],
            names(new - old), names(old - new), full,
            names(teach[dex]["tm"]), names(teach[dex]["tutor"]),
            names(teach[dex]["egg"])))
    lines += [
        "Totals: level-up +%d / -%d moves; TM/HM +%d, tutor +%d, egg +%d." % (
            totals["adds"], totals["drops"], totals["tm"], totals["tutor"],
            totals["egg"]),
        "",
        "| # | Species | From | Level-up adds | Level-up drops | New level-up"
        " list | TM/HM adds | Tutor adds | Egg adds |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ] + rows
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pokeapi", required=True)
    ap.add_argument("--dump", required=True, nargs="+",
                    help="adv_dump output, Emerald first, then FR/LG")
    ap.add_argument("--new-ids", required=True)
    ap.add_argument("--new-rows", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--keep", choices=["stab", "none", "all"], default="stab")
    args = ap.parse_args()
    dumps = [read_dump(path) for path in args.dump]
    rom, names, info = dumps[0]
    newest = newest_lists(read_csv(os.path.join(args.pokeapi,
                                                "pokemon_moves.csv")))
    new = read_new_moves(args.new_ids, read_csv(
        os.path.join(args.pokeapi, "moves.csv")))
    data = build(rom, names, info, newest, evolution_levels(rom), args.keep,
                 new, read_new_rows(args.new_rows))
    teach = teachables([d[0] for d in dumps], names, newest)
    write_lua(args.out, data, teach)
    if args.report:
        write_report(args.report, rom, data, teach, set(new))


if __name__ == "__main__":
    main()
