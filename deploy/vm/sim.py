"""Reconstruct the board state at any step of an Epsilon result.

The Epsilon result stores:
  rounds[i].start           - initial state at round start
  rounds[i].steps[j]        - either an event (actor/delta/event) or a
                              decision (seat/candidates/chosen)

Delta fields in events are JavaScript Array.splice format:
  [start_index, remove_count, *new_items]

e.g.  hand: [4, 8, "7m", "1p", ...] means
      hand.splice(4, 8, "7m", "1p", ...)

This module replays the events up to (not including) a target step
index and exposes the resulting state so a renderer can draw it.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field


@dataclass
class PlayerState:
    score: int = 25000
    riichi: bool = False
    hand: list = field(default_factory=list)  # concealed, sorted
    draw: str | None = None                   # just-drawn tile not yet sorted
    river: list = field(default_factory=list) # list of {"tile": ..., ...}
    melds: list = field(default_factory=list) # list of {"type":..., "tiles":...}
    nuki: int = 0


@dataclass
class RoundState:
    round_index: int
    honba: int
    kyotaku: int
    dealer: int
    dora: list
    remaining: int
    active_seat: int
    players: list  # list[PlayerState], length 4

    @classmethod
    def at_start(cls, r: dict) -> "RoundState":
        start = r["start"]
        players = []
        for p in start["players"]:
            players.append(PlayerState(
                score=p.get("score", 25000),
                riichi=p.get("riichi", False),
                hand=list(p.get("hand", [])),
                draw=p.get("draw"),
                river=list(p.get("river", [])),
                melds=list(p.get("melds", [])),
                nuki=p.get("nuki", 0),
            ))
        return cls(
            round_index=r["roundIndex"],
            honba=r.get("honba", 0),
            kyotaku=start.get("kyotaku", 0),
            dealer=r.get("dealer", 0),
            dora=list(start.get("dora", [])),
            remaining=start.get("remaining", 70),
            active_seat=start.get("activeSeat", r.get("dealer", 0)),
            players=players,
        )

    def apply_event(self, step: dict) -> None:
        if "event" not in step:
            return
        delta = step.get("delta")
        if not delta:
            return
        # top-level delta fields that apply to RoundState itself
        if "remaining" in delta:
            self.remaining = delta["remaining"]
        if "activeSeat" in delta:
            self.active_seat = delta["activeSeat"]
        if "kyotaku" in delta:
            self.kyotaku = delta["kyotaku"]
        if "dora" in delta:
            # dora additions come as a splice [start, remove, *new]
            _splice(self.dora, delta["dora"])
        # per-player deltas
        for pd in delta.get("players", []):
            seat = pd["seat"]
            p = self.players[seat]
            if "score" in pd:
                p.score = pd["score"]
            if "riichi" in pd:
                p.riichi = pd["riichi"]
            if "draw" in pd:
                p.draw = pd["draw"]
            if "hand" in pd:
                _splice(p.hand, pd["hand"])
            if "river" in pd:
                _splice(p.river, pd["river"])
            if "melds" in pd:
                _splice(p.melds, pd["melds"])
            if "nuki" in pd:
                p.nuki = pd["nuki"]


def _splice(target: list, instruction) -> None:
    """Apply JS Array.splice([start, count, *items]) to target in-place."""
    if not isinstance(instruction, list) or len(instruction) < 2:
        return
    start, remove_count = instruction[0], instruction[1]
    items = instruction[2:]
    target[start:start + remove_count] = items


def state_before_step(result: dict, round_index: int, step_index: int) -> RoundState:
    """Return the board state right before step_index in the given round.

    All events with step index < step_index are applied; decision steps
    carry no state change and are skipped.
    """
    r = result["rounds"][round_index]
    state = RoundState.at_start(r)
    for i in range(step_index):
        step = r["steps"][i]
        if "event" in step:
            state.apply_event(step)
    return state
