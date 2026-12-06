import time

from src.char.BaseChar import BaseChar, SwitchPriority

from .profiles import switch_with_outro, tuning_for
from .telemetry import record_turn


class Sanhua(BaseChar):
    @property
    def is_in_csv(self):
        return {'Camellya', 'Verina'} <= {
            char.name for char in (getattr(self.task, 'chars', None) or ()) if char is not None
        }

    def do_perform(self):
        with record_turn(self, cached_skill_events=True):
            tuning = tuning_for(self)
            switch = (lambda: switch_with_outro(self)) if tuning else self.switch_next_char
            # 入场检测：如果协奏值已满，优先释放声骸技能并切换角色
            if self.is_con_full():
                self.click_echo()
                switch()
                return

            pre_ready = tuning and getattr(self.task, '_csv_cam_pre_ready', False)
            needs_top_up = tuning and (pre_ready or self.get_current_con() >= tuning['finisher_con'])
            check_intro_outro = tuning and self.has_intro

            def switch_if_intro_full():
                if check_intro_outro and self.is_con_full():
                    self.click_echo()
                    switch()
                    return True
                return False

            # 标记是否已释放共鸣解放（大招）
            liber_clicked = False
            # 标记是否已释放共鸣技能（小技能），用于避免重复补放
            skill_used = False
            # 默认重击蓄力时间
            sleep_time = 0.85
            # 短暂等待，确保状态稳定
            self.sleep(0.02)
            if switch_if_intro_full():
                return

            # 1. 优先释放共鸣技能（小技能）
            if self.resonance_available():
                resonance = self.click_resonance(send_click=False)
                skill_used = not tuning or resonance[0]
                if switch_if_intro_full():
                    return
                # 等待共鸣技能动画
                self.sleep(0.1, False)
                # 增加额外延时，确保共鸣技能完全释放
                self.sleep(0.2, False)
                # 检测协奏值是否已满
                if self.is_con_full():
                    self.click_echo()
                    switch()
                    return

            # 2. 释放共鸣解放（大招）
            if self.click_liberation(send_click=False):
                liber_clicked = True
                if switch_if_intro_full():
                    return
                # 大招有动画，需要等待播放
                self.sleep(0.15, False)
                # 检测协奏值是否已满
                if self.is_con_full():
                    self.click_echo()
                    switch()
                    return
                # 重置计时器，用于后续重击持续时间计算
                start = time.time()
            else:
                if switch_if_intro_full():
                    return
                # 如果没有释放大招，也重置计时，以计算重击时间
                start = time.time()

            if tuning and not needs_top_up and not skill_used and not liber_clicked:
                self.continues_normal_attack(tuning['quick_swap_attack_s'])
                switch()
                return

            # 3. 长按鼠标进行重击（蓄力时间已缩短，不再额外增加）
            try:
                self.task.mouse_down()
                # 扣除因冻结/动画等消耗的时间，调整实际的按住鼠标持续时间
                sleep_time -= self.time_elapsed_accounting_for_freeze(start)
                self.logger.info('Sanhua to_sleep {}'.format(sleep_time))
                if sleep_time > 0:
                    self.sleep(sleep_time, False)
            finally:
                self.task.mouse_up()
            if switch_if_intro_full():
                return
            # 短暂停顿，确保动作衔接
            self.sleep(tuning['detonation_recovery_s'] if tuning else 0.8)
            # 重击后检测协奏值是否已满
            if self.is_con_full():
                self.click_echo()
                switch()
                return

            # 如果释放了大招且之前没有释放小技能，则补放小技能（保证两个技能都释放）
            if liber_clicked and not skill_used:
                self.click_resonance(send_click=False)
                if switch_if_intro_full():
                    return
                self.sleep(0.3)
                # 补放小技能后检测协奏值
                if self.is_con_full():
                    self.click_echo()
                    switch()
                    return

            if needs_top_up:
                con_fill_s = tuning['con_fill_s'] if pre_ready else tuning['top_up_s']
                self.top_up_concerto(tuning['top_up_step_s'], con_fill_s)

            # 最终检测：如果协奏值已满，释放声骸技能
            if self.is_con_full():
                self.click_echo()

            # 切换至下一个角色
            switch()

    def top_up_concerto(self, step_s, con_fill_s):
        deadline = time.monotonic() + con_fill_s
        while not self.is_con_full():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self.resonance_available():
                self.send_resonance_key()
                self.record_resonance_use()
            step = min(step_s, remaining)
            self.continues_normal_attack(step, interval=step, until_con_full=True)

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        if current_char and tuning_for(self):
            pre_ready = getattr(self.task, '_csv_cam_pre_ready', False)
            if current_char.name == 'Camellya':
                if pre_ready or not has_intro:
                    return SwitchPriority.MUST
                verina = next(char for char in self.task.chars if char is not None and char.name == 'Verina')
                if self.resonance_available() or self.liberation_available():
                    return SwitchPriority.MUST
                if verina.current_con == 1 or verina.liberation_available():
                    return SwitchPriority.LOW
                return SwitchPriority.MUST
            if current_char.name == 'Verina' and has_intro:
                return SwitchPriority.MUST if pre_ready else SwitchPriority.NO
        return super().get_switch_priority(current_char, has_intro, target_low_con)
