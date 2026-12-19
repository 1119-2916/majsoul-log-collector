"""candidates の kind 集合を見て、呼ぶべき観点モジュールを決める。

同じ step に対して複数モジュールが並行で呼ばれる場合があり、
それぞれの結果は result['modules'][module_name] に束ねられる。
"""
from __future__ import annotations

from sim import RoundState
from actions import decode

from . import own_discard
from . import own_riichi
from . import own_kan
from . import own_added_kan
from . import opponent_call
from . import opponent_ron


def _candidate_kinds(decision: dict) -> set[tuple[str, bool]]:
    """Return the set of (kind, riichi_flag) tuples in candidates.

    decisions.jsonl stores {action_id, loss, kind, label} per candidate
    (extract.py drops the riichi flag), so re-decode from action_id for
    an authoritative kind+riichi.
    """
    kinds: set[tuple[str, bool]] = set()
    for c in decision.get("candidates", []):
        info = decode(c["action_id"])
        kinds.add((info["kind"], bool(info["riichi"])))
    return kinds


def _select_modules(decision: dict, state: RoundState, my_seat: int
                    ) -> list[tuple[str, callable]]:
    """Return a list of (module_name, analyze_fn) for this decision.

    Rules (from Round 5 of the design grilling):
      - active_seat == my_seat (自家手番):
          contains discard(riichi=True)  -> own_riichi
          contains discard(riichi=False) -> own_discard
          contains ankan                 -> own_kan
          contains kakan                 -> own_added_kan
          contains tsumo_agari / kyushu  -> skip (handled by exclusion)
      - active_seat != my_seat (他家手番):
          contains ron_agari             -> opponent_ron
          contains pon/chi/daiminkan/pass-only -> opponent_call
    """
    kinds = _candidate_kinds(decision)
    bare_kinds = {k for k, _ in kinds}

    # skip pure win/kyushu decisions (no multi-option tradeoff worth
    # analyzing with ukeire)
    if bare_kinds == {"tsumo_agari"} or bare_kinds == {"kyushu"} \
            or bare_kinds == {"tsumo_agari", "kyushu"}:
        return []

    mods: list[tuple[str, callable]] = []
    if state.active_seat == my_seat:
        has_riichi_discard = ("discard", True) in kinds
        has_bare_discard = ("discard", False) in kinds
        if has_riichi_discard:
            mods.append(("own_riichi", own_riichi.analyze))
        if has_bare_discard:
            mods.append(("own_discard", own_discard.analyze))
        if "ankan" in bare_kinds:
            mods.append(("own_kan", own_kan.analyze))
        if "kakan" in bare_kinds:
            mods.append(("own_added_kan", own_added_kan.analyze))
    else:
        if "ron_agari" in bare_kinds:
            mods.append(("opponent_ron", opponent_ron.analyze))
        if bare_kinds & {"pon", "chi", "daiminkan"} \
                or (bare_kinds == {"pass"}):
            mods.append(("opponent_call", opponent_call.analyze))
    return mods


def dispatch(state: RoundState, my_seat: int, decision: dict) -> dict:
    """Return {module_name: result_dict} for this decision."""
    out: dict = {}
    for name, fn in _select_modules(decision, state, my_seat):
        try:
            out[name] = fn(state, my_seat, decision)
        except Exception as e:  # noqa: BLE001
            out[name] = {"status": "error",
                         "error": f"{type(e).__name__}: {e}"}
    return out
