"""BV1QfrVYNEna contract: one 14s startup, then the 25s loop repeated.

Notation from the video's own captions:
  A = normal string, Z = heavy, E = resonance skill, EE = both E stages,
  R = liberation, Q = echo, 闪 = dodge, EAEEERQ / EEAZR = literal key order.
"""
from dataclasses import dataclass


class AxisFault(RuntimeError):
    pass


@dataclass(frozen=True)
class Stage:
    name: str
    role: str
    actions: tuple
    next_role: str
    outro: bool


class UltEvidence:
    """Tracks Carlotta's 4/3/2/1 ammunition counter across an ult.

    The end is only accepted after the count has run down to 1 and the badge has
    stayed gone for three HUD-readable samples, so a missing read cannot pass.
    """

    def __init__(self):
        self.observed = []
        self.last = None
        self.stable = 0

    def observe(self, counter, cooldown, hud):
        if counter is not None:
            if counter != self.last:
                self.observed.append(counter)
                self.last = counter
            self.stable = 0
            return False
        if not hud or 1 not in self.observed:
            return False
        self.stable += 1
        return self.stable >= 3


class FinaleReturn:
    """Observe a substantial cinematic followed by stable same-character HUD.

    This is only one completion signal. The caller must also require ordered
    ammunition and a normal liberation cooldown before ending protection.
    """

    def __init__(self, actor_index, min_hidden=.6, min_stable=.12):
        self.actor_index = actor_index
        self.min_hidden = min_hidden
        self.min_stable = min_stable
        self.hidden_since = None
        self.hidden_seconds = 0.0
        self.cinematic_seen = False
        self.returned_since = None
        self.stable_frames = 0

    def observe(self, counter, hud, slot, now):
        if not hud:
            if self.hidden_since is None:
                self.hidden_since = now
            self.returned_since = None
            self.stable_frames = 0
            return False
        if self.hidden_since is not None:
            self.hidden_seconds = now-self.hidden_since
            self.cinematic_seen = self.hidden_seconds >= self.min_hidden
            self.hidden_since = None
        if counter is not None or slot != self.actor_index:
            self.cinematic_seen = False
        if not self.cinematic_seen:
            self.returned_since = None
            self.stable_frames = 0
            return False
        if self.returned_since is None:
            self.returned_since = now
        self.stable_frames += 1
        return self.stable_frames >= 3 and now-self.returned_since >= self.min_stable


# 启动轴：珂EE起手 → 切折枝A1 → 守 AAAZ闪AARQ
#         → 折 EAEEERQ → 珂 EEAZR + E E Q → 守变奏入场
STARTUP = (
    Stage('s1-carlotta-ee', 'Carlotta', ('EE',), 'ShoreKeeper', False),
    # Video 0:42: 切守岸人 A、A、A、E -- one normal string plus her skill.
    Stage('s2-shorekeeper-aaae', 'ShoreKeeper', ('A1', 'E'), 'Zhezhi', False),
    Stage('s3-zhezhi-a1', 'Zhezhi', ('A1',), 'ShoreKeeper', False),
    # Startup adjustment: after the dodge, use one normal string before RQ;
    # the second heavy caused Shorekeeper's butterfly transformation too often.
    Stage('s4-shorekeeper-aaaz', 'ShoreKeeper',
          ('A1', 'Z', 'DODGE', 'A1', 'R', 'Q'), 'Zhezhi', True),
    # On the second Zhezhi entry, add one normal-input window before EA to
    # finish filling her forte/resource before the conversion sequence.
    Stage('s5-zhezhi-a1-eaeeerq', 'Zhezhi', ('A1', 'EA', 'EEE', 'R-with-topup', 'Q'), 'Carlotta', True),
    Stage('s6-carlotta-eeazr-eeq', 'Carlotta',
          ('EE', 'A', 'Z', 'full-R', 'EE-after-R', 'Q'), 'ShoreKeeper', True),
)

# 循环轴：守 AAAE → 折 A1 + EAEEERQ → 珂 EEAZR + E E Q → 守
LOOP = (
    Stage('l1-shorekeeper-aaae', 'ShoreKeeper', ('A1', 'E'), 'Zhezhi', False),
    Stage('l2-zhezhi-a1', 'Zhezhi', ('A1',), 'ShoreKeeper', False),
    # 2:02 of the video: 切回守岸人 ZRQ. I had dropped this whole shorekeeper
    # turn, which is why she never ulted past the first loop.
    Stage('l3-shorekeeper-zrq', 'ShoreKeeper', ('Z', 'R-with-topup', 'Q'), 'Zhezhi', True),
    Stage('l4-zhezhi-eaeeerq', 'Zhezhi', ('EA', 'EEE', 'R-with-topup', 'Q'), 'Carlotta', True),
    Stage('l5-carlotta-eeazr-eeq', 'Carlotta',
          ('EE', 'A', 'Z', 'full-R-with-topup', 'EE-after-R', 'Q'), 'ShoreKeeper', True),
)


class Axis:
    def __init__(self, limit=None, startup_only=False):
        self.index = 0
        self.startup = True
        self.startup_only = startup_only
        self.finished = False
        self.cycles = 0
        self.faulted = False
        self.limit = limit

    @property
    def stages(self):
        return STARTUP if self.startup else LOOP

    @property
    def stage(self):
        return self.stages[self.index]

    @property
    def complete(self):
        return self.limit is not None and self.cycles >= self.limit

    def step(self, io):
        if self.faulted or self.complete or self.finished:
            return False
        stage = self.stage
        try:
            io.event('begin', stage=stage.name, cycle=self.cycles)
            io.select(stage.role)
            for action in stage.actions:
                io.execute(stage.role, action)
            io.handoff(stage.next_role, stage.outro)
        except Exception:
            self.faulted = True
            io.event('axis-faulted', stage=stage.name)
            io.release()
            raise
        self.index += 1
        if self.index == len(self.stages):
            self.index = 0
            if self.startup:
                self.startup = False
                if self.startup_only:
                    # Test the opening only: stop before the first loop round.
                    self.finished = True
                    io.event('startup-complete')
            else:
                self.cycles += 1
                io.event('rotation-complete', cycle=self.cycles)
        return True
