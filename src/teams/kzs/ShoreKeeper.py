from src.char.ShoreKeeper import ShoreKeeper as NativeShoreKeeper
from src.char.BaseChar import BaseChar


class ShoreKeeper(NativeShoreKeeper):
    def driver(self):
        main = next(c for c in self.task.chars if c and c.name == 'Carlotta')
        return main.do_perform.__globals__['AxisDriver'].for_task(self.task)

    def do_perform(self):
        return self.driver().run(self)

    def f_break(self, *args, **kwargs):
        return False

    def on_combat_end(self, chars):
        return BaseChar.on_combat_end(self, chars)
