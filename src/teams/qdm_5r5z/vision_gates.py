"""HUD and resource gates for the three-character rotation."""

import time

from src.Labels import Labels


class VisionGates:
    def mor_hold_burst(self, mor, tag='morBurst', e_after=None, cap=None,
                       already_down=False, keep_down=False, air_is_enough=False):
        """莫宁的强化重击: 【一次按下, 一路按住】, 中途插一发 E, 核心满了它自己出手。

        =============== 为什么是"一路按住"而不是"点到亮再按" ===============
        视频里两处莫宁段都是干净的单次长按(启动轴 1.80 秒、循环轴 4.67 秒),
        中间只有一发 E, 没有任何点击。而且这个形状是【算得出来的】:
        她的核心全在每一段普攻的第 1 帧给(帧表 A1-1 +20 / A2-1 +43 / A3-1 +37 = 100),
        派生帧之和 0.35+0.75+0.65 = 1.75 秒 —— 也就是按住连打到 A3 那一刻核心刚好满,
        强化重击直接接上。自己去数点击、去卡时机都是多余的。

        【按住跨得过切人和入场不响应期】: 莫宁的 QTE 写着"第80F前不能切人、不响应
        输入"(1.33 秒), 那一段里的【点击】会被整个吞掉, 而按住是个持续状态,
        不响应期一过游戏自己就开始连打。所以循环轴那一发是【切人之后 0.33 秒就按下去】。

        Args:
            e_after: 按下之后这么久发 E(None = 这一格没有 E)。E1-伤害 的核心回收
                是 100, 一发填满核心 —— 但【不能更早】, 入场不响应期里发的 E 是白发。
            already_down: 鼠标已经按住了(切人前就按下的那种), 不要再按一次。
                【绝对不能补 mouse_down】: PostMessage 后端每次 mouse_down 都会投
                一条 WM_ACTIVATE, 窗口收到就把已经按住的状态打断。
            keep_down: 确认出手之后【不松手】就返回, 由调用方拿去跟切人重叠
                (见 opener_mor_r_heavy)。没确认出手的那一轮照常松手 ——
                否则重试时那次 mouse_down 会把已经按住的状态打断。
            air_is_enough: 【人升天了就算出手, 不等核心被清空】。
                (用户 2026-09-07 实机: 这一格连续两轮都慢 0.80 秒)
                根因在帧表 r4255: 强化重击【第48F 才清空核心】= 0.80 秒 ——
                而"forte 先满后空"里的那个"空"正是核心被清空, 也就是
                【重击第 1 帧就在出手了, 我们要等 0.80 秒后才发现】。
                强化重击的位置状态是【地转空】, 发生帧 22F(0.37 秒), 所以
                on_air(原版 has_long_action2)比清空核心【早 0.43 秒】,
                而且它同样能保证"重击确实打出来了"(没打出来人不会上天)。
                【只有启动轴那一格传 True】: 循环轴后面接的是 R, 那边的
                L_MOR_HEAVY_TO_R 是从松手算的实测值, 提前松手会把 R 一起提前。

        Returns: 强化重击有没有确认出手。

        判据是【回路条右边那个鼠标图标】(is_mouse_forte_full = task.find_mouse_forte):
        先看到它亮(核心满), 再看到它灭(被强化重击吃掉) = 这一发确认放出去了。
        两边都要连着读到 MOR_FORTE_CONFIRM 帧才认 —— 单帧抖动两个方向都会骗人。
        """
        cap = self.MOR_HOLD_CAP if cap is None else cap
        # 【读不到条时的兜底时长要盖过 E】: 不然发 E 之前就松手了
        blind = max(self.MOR_HOLD_BLIND,
                    (e_after or 0) + self.MOR_E_TO_HEAVY_BLIND)
        if not already_down:
            self.task.mouse_down()
            self.holding_attack = True
        start = time.time()
        self.macro_mark(f'{tag}_down')
        e_sent = e_after is None
        full_seen = False
        full_streak = empty_streak = 0
        fired = False
        why = 'CAP'
        trace = []
        last_sample = 0.0
        # 【所有判据的锚点是"HUD 在场之后过了多久", 不是"按下之后过了多久"】
        # (2026-09-07, 为了让这一格能按穿大招演出)。
        # 启动轴现在是【R 一发出去就按住】—— 而莫宁大招隐藏 HUD 288F(4.8 秒),
        # 那 4.8 秒里 is_mouse_forte_full 什么都读不到, 拿按下时刻当锚点的话
        # MOR_HOLD_BLIND(2 秒)会在演出中途就把手松开, 整发升天重击丢掉。
        # 用 HUD 当锚点: 演出期间根本不计时, HUD 一回来才开始算 ——
        # 循环轴那边 HUD 一直在, live_at 第一帧就落地, 行为跟以前一样
        live_at = None
        gone_at = None
        frozen = 0.0
        try:
            while self.time_elapsed_accounting_for_freeze(start) < cap:
                self.task.next_frame()
                now = time.time()
                try:
                    on_hud = bool(self.task.in_team()[0])
                except Exception:
                    on_hud = True
                if on_hud:
                    if live_at is None:
                        live_at = now
                    if gone_at is not None:
                        # 这一段演出要计入 freeze, 否则框架会当成"这个角色磨蹭了 5 秒"
                        frozen += now - gone_at
                        gone_at = None
                elif gone_at is None:
                    gone_at = now
                # elapsed 只用来兜 cap; 下面每一处判据用的都是 live
                elapsed = now - start
                live = 0.0 if live_at is None else now - live_at
                if not e_sent and live >= e_after:
                    e_sent = True
                    self.mor_send_e(mor, tag)
                    continue
                try:
                    full = bool(mor.is_mouse_forte_full())
                except Exception:
                    full = False
                try:
                    airborne = bool(mor.on_air())
                except Exception:
                    airborne = False
                if now - last_sample >= self.MOR_HOLD_SAMPLE:
                    last_sample = now
                    trace.append(f'{elapsed:.1f}:{int(full)}{int(airborne)}'
                                 f'{"" if on_hud else "H"}')
                if full:
                    full_streak += 1
                    empty_streak = 0
                else:
                    empty_streak += 1
                    full_streak = 0
                # 【切进来的头 MOR_FORTE_MIN 秒读到满一律不算】: 变奏那一刹那屏幕上
                # 还是上一个角色的 HUD, 而这个图标是按固定屏幕区域找的
                if full_streak >= self.MOR_FORTE_CONFIRM and live >= self.MOR_FORTE_MIN:
                    full_seen = True
                # ---- 出手确认: 两条判据, 取先成立的那个 ----
                # 【E 还没发就一律不算】(2026-09-06 干跑抓到)。轴上这一格是
                # "3A -> E -> 重击", 而核心有可能在 E 之前就被上一轮的残留顶满 ——
                # 那时判成"重击出手了"直接返回, 这一格的 E 就整个丢了(后面 R 的
                # 能量和下一轮的核心都靠它)。所以出手判据要跟 E 绑在一起
                # a) 【核心满着 + 手一直按着 = 强化重击必然出手, 不去确认它】
                # ===== 这是 2026-09-07 连调四轮之后定下来的形状, 别再改回去 =====
                # 实机 trace(启动轴, 时刻:forte位+air位+H):
                #     4.5:00H  4.8:10  5.1:10  5.3:10  5.6:00
                # HUD 在 4.68 回来, 那一帧 forte 已经是 1(核心早满了); 而 forte 在
                # 5.6 灭 —— 灭 = 帧表 r4255 的"第48F清空核心"= 起手后 0.80 秒,
                # 【反推出重击在 HUD 回来后 0.12 秒就起手了】。
                # 可两个"已经出手"的信号(on_air / 核心清空)都要 0.92 秒才亮,
                # 于是那 0.8 秒【全是纯检测延迟】—— 重击早打出去了, 我们还在等确认。
                # (试过的两条弯路, 都被实机否掉了:
                #  · on_air 更早? 不 —— 它跟"清空核心"几乎同时到;
                #  · 演出结束松一下再按给个新按下沿? 无效 —— 两轮时长 5.64/5.66,
                #    说明长按穿过演出本来就是生效的, 缺的从来不是按下沿。)
                # 所以这里【不等任何确认】: 核心满 + 按住 = 它一定会出手,
                # 压 MOR_HEAVY_LEAD 让它起手, 然后手不松直接去切人 ——
                # 切人键会被升天动画挡着重发, 重击照样演完(合轴)。
                if (air_is_enough and e_sent
                        and full_streak >= self.MOR_FORTE_CONFIRM
                        and live >= self.MOR_HEAVY_LEAD):
                    fired, why = True, 'lead'
                    break
                # b) 升天 —— 兜底: 上面那条要求 forte 读得到, 读不到时靠这个
                if air_is_enough and e_sent and airborne and live >= self.MOR_AIR_MIN:
                    fired, why = True, 'air'
                    break
                # b) 核心被清空 —— 帧表 r4255 写着【第 48F】= 0.80 秒, 慢得多,
                #    留着当 on_air 读不到时的兜底。这一条【保留 full_seen】,
                #    它要防的正是"变奏那一刹那读到上一个角色的 forte"
                if full_seen and e_sent and empty_streak >= self.MOR_FORTE_CONFIRM:
                    fired, why = True, 'forte'
                    break
                # 【一直读不到条就退化成盲打】: 空中/演出里那个图标常常渲染不出来,
                # "先满再空"这个判据永远不成立, 一路按到 cap 是纯亏的
                if not full_seen and live >= blind:
                    why = 'blind'
                    break
                self.macro_wait(0.01)
        finally:
            if fired and keep_down:
                # 【不松手直接交给切人】: 那 MOR_HEAVY_TAIL 的作用是"让动作走完",
                # 而切人循环本来就一直按着, 这一段等待是多余的
                pass
            else:
                if fired and self.MOR_HEAVY_TAIL > 0:
                    # 确认出手之后再按住一点点, 让动作走完(松早了会掐掉收招)
                    self.macro_wait(self.MOR_HEAVY_TAIL)
                self.release_attack()
        if gone_at is not None:
            frozen += time.time() - gone_at
        if frozen > 0:
            self.add_freeze_duration(start, frozen)
        self.macro_mark(f'{tag}_up({why},{time.time() - start:.2f}s'
                        f'{",anim%.2f" % frozen if frozen > 0 else ""})')
        self.logger.info(f'{tag} forte trace: {" ".join(trace)}')
        if not fired:
            # 【blind 不是异常】: 莫宁的 mouse_forte 模板实测基本读不到
            # (弗坎莫那边量过: 变奏段 0/30 命中), 这一段本来就是按定时走的
            level = self.logger.info if why == 'blind' else self.logger.warning
            level(f'{tag}: 强化重击没【确认】出手({time.time() - start:.2f}s, why={why}, '
                  f'条亮过={full_seen}) — why=blind 是正常路径(判据读不到, 按定时松手); '
                  f'CAP 才是异常, 看 trace 一直是 0 就是核心没充上去')
        return fired

    def mor_click_heavy(self, mor, tag='morHeavy', e_after=None, cap=None):
        """莫宁: 【点】普攻攒核心 -> 强化重击图标一亮就按住 MOR_HEAVY_HOLD 秒放出来。

        =============== 形状照爱琳莫 (用户 2026-09-07 指定) ===============
        用户: "莫宁这里我们做过很多很多次的, 你参考一下之前我们循环轴莫宁是什么流程"。
        `Aemeath__Linnai__Mornye/Mornye.py` 的 not_on_air_actions 原文:
            while ...: click(); click_resonance(); sleep(0.1)
                       if is_mouse_forte_full(): heavy_attack(); sleep(0.3)
        而 BaseChar.heavy_attack(duration=0.6) = mouse_down -> sleep(0.6) -> mouse_up。

        【跟"一路按住"那版差三处, 每一处对应一个实机症状】:
          1. 攒核心用【点】不是按住 —— 按住会被游戏当成"持续普攻", 重击不触发,
             这就是"有时候重击没放出来";
          2. 重击是【图标亮之后独立按 0.6 秒】, 不是从头按到尾 —— 一路按住那版
             要按 4.5 秒才松手, 多出来的近 4 秒就是"重击放完了愣一会才接R";
          3. 判据是【单帧命中】—— 弗坎莫那边量过这个图标"一段只亮 0.05 秒",
             要求连读 MOR_FORTE_CONFIRM=2 帧根本抓不到, 于是每轮都退化成盲打。

        【只给循环轴用】: 启动轴那一格是"R 一发出去就按住、穿过整段大招演出",
        判据(lead/air)在那边命中得到, 形状本来就该不一样 —— 见 opener_mor_r_heavy。

        Returns: 强化重击有没有真的放出去(图标亮过 = 核心确实满过)。
        """
        cap = self.L_MOR_FILL_CAP if cap is None else cap
        start = time.time()
        e_sent = e_after is None
        lit = False
        clicks = 0
        trace = []
        last_sample = 0.0
        e_at = None
        while self.time_elapsed_accounting_for_freeze(start) < cap:
            now = time.time()
            elapsed = now - start
            if not e_sent and elapsed >= e_after:
                e_sent = True
                e_at = time.time()
                self.mor_send_e(mor, tag)
                continue
            self.click()
            clicks += 1
            self.macro_wait(self.MOR_A_INTERVAL)
            self.task.next_frame()
            try:
                full = bool(mor.is_mouse_forte_full())
            except Exception:
                full = False
            if now - last_sample >= self.MOR_HOLD_SAMPLE:
                last_sample = now
                # 【两路一起采】: mouse_forte(右边那个图标) + forte 条本身。
                # 图标读不到时, 条的读数能区分"核心真没满"和"只是图标没渲染"
                try:
                    bar = bool(mor.is_forte_full())
                except Exception:
                    bar = False
                trace.append(f'{elapsed:.1f}:{int(full)}{int(bar)}')
            # 【单帧命中就走】: 不要连读确认, 那个图标亮的时间比一次轮询还短
            if full and e_sent:
                lit = True
                break
            # 【图标读不到就按定时走】(2026-09-07 实机: trace 全程 0, 每轮都点满
            # 上限 4.28 秒 —— 那就是用户看到的"后面又A了几下才打重击")。
            # E1-伤害 的发生帧是 44F(0.73 秒)、核心回收1=100 —— 也就是 E 按下去
            # 0.73 秒后核心必然满。等它 MOR_E_TO_HEAVY 秒就够, 不用非要看见图标
            if e_sent and e_at is not None and time.time() - e_at >= self.MOR_E_TO_HEAVY:
                break
        self.macro_mark(f'{tag}Fill({"lit" if lit else "CAP"},A x{clicks},'
                        f'{time.time() - start:.2f}s)')
        if trace:
            self.logger.info(f'{tag} forte trace: {" ".join(trace)}')
        # ---- 图标亮了(或者到点了)就按住这么久, 把重击放出来 ----
        # 【固定时长, 不读屏】: 爱琳莫那边就是 heavy_attack(0.6) 一个定值;
        # 想"等它出手"是做不到的 —— 出手信号(核心被清空)要 0.80 秒才亮,
        # 见 [[工具-detection-lag]] 那条
        self.task.mouse_down()
        self.holding_attack = True
        self.macro_mark(f'{tag}_down')
        try:
            self.macro_wait(self.MOR_HEAVY_HOLD)
        finally:
            self.release_attack()
        self.macro_mark(f'{tag}_up({self.MOR_HEAVY_HOLD:.2f}s)')
        self.macro_wait(self.MOR_HEAVY_SETTLE)
        if not lit:
            self.logger.info(f'{tag}: 图标一直没亮({cap:.1f}s, {clicks} 下A) — '
                             f'核心可能没充满, 也可能是这个图标在她身上读不到'
                             f'(弗坎莫实测: 变奏段 0/30 命中)。按定时把重击放了')
        return lit

    def mor_send_e(self, mor, tag='mor'):
        """把莫宁的 E 发出去, 【一直重发到真的进了 CD】。

        单发赌的是"这一下没被动画吞掉", 而进没进 CD 是查得到的
        (task.get_cd('resonance') > 0)。查得到就别赌。
        【重发期间不点普攻】: 这一格正在长按, 点击会把按住松开。
        """
        end = time.time() + self.MOR_E_FIRE_TIME_OUT
        n = 0
        min_cd = float(self.MOR_E_CD_CONFIRM_MIN or 0.0)
        while time.time() < end:
            cd = self.task.get_cd('resonance')
            if (n > 0 and cd >= min_cd and cd > 0) or (min_cd <= 0.0 and cd > 0):
                break
            mor.send_resonance_key()
            n += 1
            self.macro_wait(self.MOR_E_RESEND_INTERVAL)
            self.task.next_frame()
        cd = self.task.get_cd('resonance')
        fired = (n > 0 and cd >= min_cd and cd > 0) if min_cd > 0.0 else (cd > 0)
        mor.record_resonance_use()
        self.macro_mark(f'{tag}E({"ok" if fired else "NOCD"},x{n})')
        if not fired:
            self.logger.warning(f'{tag}: E 发了 {n} 次也没进 CD — 多半被入场/普攻动画吞着')
        return fired

    def qing_mark(self, label):
        try:
            return bool(self.task.find_one(label, threshold=self.QING_H2_THRESHOLD))
        except Exception:
            return False

    def qing_hold_burst(self, qing, tag='qingHold', hold_since=None, skip_z1=False):
        """清宵: 【一次按下, 一路按住】走完 重击(弦剑) -> 昙体仙身 -> 强化4A
        -> 强化重击(天钧荡煞)。

        =============== 为什么是一路按住 (2026-09-06 更正) ===============
        上一版按"心剑意靠【点】普攻攒、长按不攒"写成"点 -> 长按 -> 点 -> 长按",
        那是从实机 trace 反推的, 反推错了。官方帧表把这件事讲死了(r1255):
          心剑意 <- 【增幅强化A 造成伤害后获得】
          强化状态(昙体仙身) <- 施放重击后获得, 【状态期间 A 替换为 强化A】
        也就是仙身里的普攻本来就是强化A, 而长按打出来的连续普攻同样是强化A ——
        照样攒心剑意。视频作者启动轴按了 8.30 秒、循环轴 7.67 秒, 中间一次都没松手,
        两发重击都打全了。

        =============== 用户 2026-09-07 口述的流程 ===============
          "清宵有两段强化重击: 第一段就是处决以后继续长按攻击键, 她会打出第一段
           强化攻击, 随后会【改变回路条】; 我们要继续打, 直到【第二个强化重击图标
           亮起又暗下】说明打完了, 此时再接 R"
        所以整段只认一个信号: **回路条右边那个强化重击图标的"亮起 -> 暗下"周期**,
        数满两次才松手。第一次是琴心/剑韵满 -> 第一段重击吃掉, 回路条换成心剑意;
        第二次是心剑意满 -> 天钧荡煞吃掉。
        【要数"总共两次", 不能数"比第一段结束时多一次"】: 第一段有可能是靠 h1 标记
        兜底提前结束的(标记灭得比图标暗得早), 那时第一次周期还没走完 ——
        按"多一次"算就会把第一段的那次当成第二段, 又是"第二段没打完就 R"。

        =============== 两发各自的判据(h1/h2 已降级为兜底) ===============
        - 第一发(弦剑, h1): 进来的时候 h1 标记是亮的(琴心/剑韵刚满), 【等它灭】
          = 资源被消耗掉了 = 这一发出手了。帧表 r1154: "第59F清空琴心、剑韵"。
        - 第二发(天钧荡煞, h2): 【等队伍 HUD 掉下去】。帧表 r1208 写着强化重击
          "隐藏HUD 持续帧=180" = 3.00 秒, 这是全轴最硬的一个信号 ——
          比等 h2 标记亮起可靠得多(心剑意一满就自动出手, h2 亮着的时间可能只有几帧)。
          h2 标记亮过也算, 两条取或。

        【松手之后不要马上发 R】: 那 3 秒隐藏 HUD 会让 fire_lib 的判据
        ("HUD 掉下去 = 演出开始")当场假成立, 一发 R 都没进去却记成放出去了。
        调用方要先 wait_hud_back。

        Args:
            hold_since: 【手已经在别处按下去了】时传按下的时刻(见 qing_air_open 的
                hold_at_e2)。这里就【不再补一次 mouse_down】—— PostMessage 后端
                每次都会投一条 WM_ACTIVATE, 窗口收到就把已经按住的状态打断,
                补那一下等于把长按掐了。
                所有的门(Z1_MIN / Z2_MIN / HOLD_CAP)量的都是"按住了多久",
                所以计时起点也跟着挪到真正按下的那一刻, 阈值不用改。

        Returns: (h1 出手了没有, h2 出手了没有)
        """
        if hold_since is None:
            self.task.mouse_down()
            self.holding_attack = True
            start = time.time()
            self.macro_mark(f'{tag}_down')
        else:
            start = hold_since
            self.macro_mark(f'{tag}_down(early,{time.time() - start:.2f}s前按下)')
        h1_done = bool(skip_z1)
        h2_done = False
        z2_cycle_target = 1 if skip_z1 else 2
        z2_min_elapsed = 0.25 if skip_z1 else self.S_QING_Z2_MIN
        # 【天钧荡煞是靠哪条判据出来的】: 现在只进日志(hud/mark/forte 三选一) ——
        # 上一版调用方要靠它决定"要不要先盲等 3 秒再发 R", 而 fire_lib_through_anim
        # 已经把两种情况都吃下了(它自己判 HUD 掉过没有), 所以这里不再是个开关
        by_hud = False
        h1_seen = h2_seen = False    # 判"灭"之前必须先确认它亮过
        h1_lit_streak = 0            # h1 连着亮了几帧(防单帧误匹配)
        h2_lit_streak = 0            # h2 连着亮了几帧(用于重试态识别已在仙身)
        z1_at = 0.0                  # 弦剑判出手的时刻, 阶段 2 的最短时长从它算起
        hud_back_seen = False        # HUD 回来过没有(处决时停会让它一进来就是掉的)
        gone_streak = h1_gone_streak = 0
        regrip_done = False
        # 【强化攻击图标(回路条右边)的亮->暗周期计数】: 用户 2026-09-07 给的判据 ——
        # "要一直按到强化攻击的图标暗下去"。清宵一段长按里它会亮暗两次:
        # 第一次是琴心/剑韵满->弦剑吃掉, 第二次是心剑意满->天钧荡煞吃掉。
        # 所以 forte_cycles 从 0 到 1 = 弦剑出手, 从 1 到 2 = 天钧荡煞出手
        forte_cycles = 0
        forte_streak = forte_dark = 0
        forte_lit = False
        trace = []
        last_sample = 0.0
        try:
            while self.time_elapsed_accounting_for_freeze(start) < self.S_QING_HOLD_CAP:
                self.task.next_frame()
                now = time.time()
                elapsed = now - start
                h1 = self.qing_mark(Labels.qingxiao_h1)
                h2 = self.qing_mark(Labels.qingxiao_h2)
                try:
                    on_hud = bool(self.task.in_team()[0])
                except Exception:
                    on_hud = True
                try:
                    forte = bool(qing.is_mouse_forte_full())
                except Exception:
                    forte = False
                # 亮/暗都要连读 MARK_CONFIRM 帧才认, 两边对称(单帧抖动两个方向都会骗人)
                if forte:
                    forte_streak += 1
                    forte_dark = 0
                    if forte_streak >= self.S_QING_MARK_CONFIRM:
                        forte_lit = True
                else:
                    forte_dark += 1
                    forte_streak = 0
                    if forte_lit and forte_dark >= self.S_QING_MARK_CONFIRM:
                        forte_lit = False
                        forte_cycles += 1
                if now - last_sample >= self.S_QING_SAMPLE:
                    last_sample = now
                    trace.append(f'{elapsed:.1f}:h1={int(h1)}h2={int(h2)}'
                                 f'f={int(forte)}c{forte_cycles}hud={int(on_hud)}')
                if not h1_done:
                    # ---- 阶段 1: 等弦剑出手 ----
                    # 【判"灭"之前必须先确认它亮过】(2026-09-07 实机抓到)。
                    # 漏了这道门的后果: trace 里有一整轮 h1 全程是 0(琴心/剑韵压根
                    # 没攒满), 而代码 0.09 秒就判"弦剑出手了"直接进阶段 2,
                    # 接着在仙身外面空按 11 秒, 最后 qingR_NOFIRE。
                    # 【"亮过"要连读 MARK_CONFIRM 帧才算】(2026-09-07 实机):
                    # 阈值 0.7 的找图会单帧误匹配, 而下面判"灭"只要 3 帧(0.03 秒)——
                    # 一次误匹配就够凑出"亮过又灭了", 实机见过 qingHoldZ1@0.29
                    h1_lit_streak = h1_lit_streak + 1 if h1 else 0
                    if h1_lit_streak >= self.S_QING_MARK_CONFIRM:
                        h1_seen = True
                    h1_gone_streak = 0 if h1 else h1_gone_streak + 1
                    h2_lit_streak = h2_lit_streak + 1 if (h2 and not h1) else 0
                    # 如果已在仙身且屏幕上直接亮着 h2 (重击2已就绪), 不再把即将放出的 Z2 错判成 Z1
                    if self.QING_RETRY_SKIP_Z1 and h2_lit_streak >= self.S_QING_MARK_CONFIRM:
                        h1_done = True
                        h2_seen = True
                        z1_at = elapsed
                        z2_cycle_target = forte_cycles + 1
                        z2_min_elapsed = 0.25
                        self.macro_mark(f'{tag}Z1(skip_h2_lit)@{elapsed:.2f}')
                        continue
                    # 【最短时长: 弦剑没这么快】。帧表 r1159 重击-4 的派生帧是 126F
                    # = 2.10 秒 —— 长按不到这个数就判"出手了"一定是误判
                    if elapsed < self.S_QING_Z1_MIN:
                        pass
                    # 【主判据: 第一个"亮起又暗下"走完 = 第一段强化重击出手】
                    elif forte_cycles >= 1:
                        h1_done = True
                        self.macro_mark(f'{tag}Z1(forte)@{elapsed:.2f}')
                    # 兜底: 图标读不到时才看 h1 标记。
                    # 【它不能是主判据】: h1 标记灭得比图标暗得早的话, 阶段 1 会提前
                    # 结束, 阶段 2 就把【第一段】的那次"亮->暗"当成第二段 ——
                    # 又是一次"第二段没打完就 R"
                    elif h1_seen and h1_gone_streak >= self.S_QING_MARK_CONFIRM:
                        h1_done = True
                        self.macro_mark(f'{tag}Z1(mark)@{elapsed:.2f}')
                    if h1_done:
                        z1_at = elapsed
                    elif elapsed >= self.S_QING_H1_WAIT:
                        # 【标记一直亮着 = 这一发没起来】。多半是按下沿被上一个动作
                        # 吃掉了 —— 松一下再按等于重新给一次按下沿
                        if not regrip_done and elapsed >= self.S_QING_REGRIP_AFTER:
                            regrip_done = True
                            self.qing_regrip(tag)
                            start = time.time()
                            continue
                        self.macro_mark(f'{tag}Z1_TIMEOUT'
                                        f'({"lit" if h1_seen else "NEVERLIT"})'
                                        f'@{elapsed:.2f}')
                        break
                else:
                    # ---- 阶段 2: 等天钧荡煞出手 ----
                    # 【主判据: 强化攻击的图标暗下去】(用户 2026-09-07:
                    # "处决完一直长按攻击键, 要一直按到强化攻击的图标暗下去")。
                    # 就是回路条右边那个 is_mouse_forte_full, 跟莫宁走同一套 ——
                    # 心剑意满它亮, 天钧荡煞把心剑意吃掉它就暗。
                    # 【比 h1/h2 找图可靠】: 实机 trace 里 h1/h2 经常整轮读不到
                    # 【数第二个"亮起又暗下"】—— 不是"比阶段1结束时多一个"。
                    # 阶段 1 可能是靠 h1 标记兜底提前结束的, 那时第一段的周期还没
                    # 走完; 认死"总共两个周期"才不会把第一段错当第二段
                    # 【最短时长: 仙身里要先攒满心剑意, 天钧荡煞没这么快】。
                    # 实机见过 qingHoldZ1@0.29 -> qingHoldZ2(hud)@0.41 —— 那一轮
                    # 是进阶段 2 时 HUD 正好掉着(前面处决的击破时停), 3 帧就凑满了
                    if elapsed - z1_at < z2_min_elapsed:
                        pass
                    elif forte_cycles >= z2_cycle_target:
                        h2_done = True
                        self.macro_mark(f'{tag}Z2(forte)@{elapsed:.2f}')
                        break
                    elif h2:
                        h2_seen = True
                    # 【HUD 判据要先确认它回来过】(2026-09-07 实机抓到的那个 bug)。
                    # 症状: qingHoldZ1@1.94 -> qingHoldZ2(hud)@2.01, 弦剑刚出手
                    # 0.07 秒就判"天钧荡煞放完了"。原因是【前面那次处决的击破时停
                    # 也会让 HUD 消失】(清宵的第一发重击在帧表里没有隐藏HUD 行,
                    # 只有强化重击 r1208 才有 180F) —— 进阶段 2 时 HUD 正掉着,
                    # gone_streak 三帧就凑满了。
                    # 所以: 先看到 HUD 在场, 之后它再掉下去才算天钧荡煞的演出
                    if on_hud:
                        hud_back_seen = True
                        gone_streak = 0
                    elif hud_back_seen and elapsed - z1_at >= z2_min_elapsed:
                        gone_streak += 1
                    if hud_back_seen and gone_streak >= self.S_QING_MARK_CONFIRM:
                        h2_done = by_hud = True
                        self.macro_mark(f'{tag}Z2(hud)@{elapsed:.2f}')
                        break
                    if h2_seen and not h2:
                        h2_done = True
                        self.macro_mark(f'{tag}Z2(mark)@{elapsed:.2f}')
                        break
                    z2_deadline = (self.S_QING_H2_WAIT if skip_z1
                                   else self.S_QING_H1_WAIT + self.S_QING_H2_WAIT)
                    if elapsed >= z2_deadline:
                        self.macro_mark(f'{tag}Z2_TIMEOUT@{elapsed:.2f}')
                        break
                    # 仙身里按了半天也没动静: 同样松一下再按
                    regrip_at = (
                        z1_at + self.QING_Z2_REGRIP_AFTER_Z1
                        if self.QING_Z2_REGRIP_AFTER_Z1 is not None
                        else self.S_QING_H1_WAIT + self.S_QING_REGRIP_AFTER
                    )
                    if not regrip_done and elapsed >= regrip_at:
                        regrip_done = True
                        self.qing_regrip(tag)
                self.macro_wait(0.01)
        finally:
            if h2_done and self.S_QING_HEAVY_TAIL > 0:
                self.macro_wait(self.S_QING_HEAVY_TAIL)
            self.release_attack()
        self.macro_mark(f'{tag}_up(h1={int(h1_done)},h2={int(h2_done)},'
                        f'{"hud" if by_hud else "mark"},{time.time() - start:.2f}s)')
        self.logger.info(f'{tag} trace: {" ".join(trace)}')
        return h1_done, h2_done, by_hud

    def qing_regrip(self, tag='qingHold'):
        """长按按了半天一发都没出来时, 松一下再按住 —— 重新给一次按下沿。

        【为什么要有这一手】: 一路长按能不能自动出手, 取决于游戏把"按住"翻译成
        连续普攻。万一按下沿被上一个动作的收招吃掉(PostMessage 后端上见过),
        那就是一路按到上限、整段作废。松 S_QING_REGRIP_GAP 再按下去,
        两种情况都能覆盖, 代价只有这几十毫秒。
        """
        self.release_attack()
        self.macro_wait(self.S_QING_REGRIP_GAP)
        self.task.mouse_down()
        self.holding_attack = True
        self.macro_mark(f'{tag}_regrip')

    def qing_air_open(self, qing, with_a4, hold_at_e2=False):
        """清宵变奏入场之后: 空中a1 -> 空中E(下落) -> 地面E -> [a4] -> (处决)。

        【她的 QTE 位置状态是空中】(帧表 r1239), 所以变奏进来人就在天上, 那几下 A
        打出来的是空中A(给剑韵, 核心回收2)。
        【第一发 E 是"空中输入E"】(帧表 r1149: "空中A3, 空中输入E施放, 落地前禁用
        空中A3"), 打出来的是空中A3-下落E, 人跟着落地 —— 轴图写的"E下落"就是它,
        【不是】地面那个 E1-行罚。
        【第二发 E 才是 E1-行罚】(帧表 r1232: 第60F +45 琴心; 而且刚放过 QTE,
        这一发额外再 +30) —— 琴心的大头全在这里。
        两发中间必须留出下落的时间(S_QING_E_GAP), 挤在一起第二发会被吞。

        Args:
            with_a4: 启动轴要补一段 a4, 循环轴不补。两版步骤条和轴图在这一点上一致 ——
                启动轴开场那一发 E 已经把琴心花过一次了。
            hold_at_e2: 【第二发 E 递出去的同时就把攻击键按下去】, 不再等它打完
                (用户 2026-09-08: "循环轴1里清宵EE接重击, 在第二个E的同时开始长按
                重击就可以, 现在你等E打完按就会有点卡顿")。
                只给【循环轴的奇数轮】用: 那一轮的处决在达妮娅 R1 之后就被吃掉了
                (实机三对循环全对得上 —— 奇数轮 denF 打出去、qingF1_skip;
                偶数轮 denF_none、qingF1_ok, 一圈只有一次击破机会), 所以这一轮
                E2 之后的"等回路 + 试处决"全是空转 —— 那 1 秒钟就是他说的卡顿。
                【E 和长按不冲突】: E 是键盘键, 长按是鼠标左键的蓄力,
                各走各的。但这一段【绝对不能再点普攻】(click 会把按住松开),
                所以下面 hold_at_e2 的分支里一次 click 都不发。
                返回的按下时刻要交给 qing_hold_burst(hold_since=) 当计时起点。
        """
        hold_since = None
        self.poking = False
        self.macro_spam(self.S_QING_INTRO_A, self.A_INTERVAL, tag='qingIntroA')
        # 【空中E 只铺不点】: 这时人在天上, 多点一下就是下落攻击, 会把落点和节奏带乱。
        # 间隔按视频的 0.17 走 —— 默认的 KEY_INTERVAL(0.10) 会在这 0.95 秒里塞十来发,
        # 而下落到落地只有 1.0 秒, 多出来的那几发正好落在"能出招"的那一帧上,
        # 会把下一步的地面 E 提前打掉
        self.spam_key(qing.send_resonance_key, self.S_QING_AIR_E,
                      tag='qingAirE', poke=False, interval=self.S_QING_E_INTERVAL)
        qing.record_resonance_use()
        self.macro_wait(self.S_QING_E_GAP)
        if hold_at_e2:
            # 按在【E2 的第一发之前】: 键流是 [按下鼠标] -> e -> e -> ... ,
            # 重击的蓄力和 E 的动作就叠在一起走, 中间没有空档
            self.task.mouse_down()
            self.holding_attack = True
            hold_since = time.time()
            self.macro_mark('qingHoldEarly_down')
        self.spam_key(qing.send_resonance_key, self.S_QING_GROUND_E,
                      tag='qingE1', poke=False, interval=self.S_QING_E_INTERVAL)
        qing.record_resonance_use()
        if with_a4:
            # A1 派生26F + A2 派生32F + A3 派生42F = 100F(1.67s) 才轮到 A4 起手,
            # 所以这一格量的是"打到第4段", 不是"点4下"
            self.macro_spam(self.S_QING_A4_WINDOW, self.A_INTERVAL, tag='qingA4')
            self.macro_wait(self.S_QING_A4_TO_F)
        elif not hold_at_e2:
            # 【循环轴偶数轮: 等第二发 E 出伤、回路涨上来再去按 F】
            # (用户 2026-09-08: "循环轴里清宵 E E F 那个F要稍微慢一点,
            #  等第二个E出伤回路满了再F")。
            # 启动轴靠上面那段 a4 天然填掉了这段时间, 循环轴没有 a4, E2 一发完
            # 就撞上 F 了。帧表 r1232: E1-行罚【第60F(1.00 秒)才获得 45 点琴心】,
            # 而 E2 那一段只铺了 S_QING_GROUND_E(0.55) —— 差的就是这一段。
            # 【用点普攻填, 不是干等】: 保住索敌(不打就没处决提示, 这条栽过),
            # 顺带攒琴心/剑韵。
            # 【奇数轮不走这里】: 手已经按住了, 这一段的点普攻会把长按松开,
            # 而且那一轮根本没有处决在等 —— 见 hold_at_e2
            # 2026-09-08 第二轮: 固定 0.60 还是早, 用户给了第二条路
            # ("或者可以识别到了强化攻击亮起再F") —— 于是改成
            # 【下限 0.75 + 盯回路条/强化攻击图标 + 上限 1.80 兜底】。
            # 【这一格是"读数滞后"帮忙的场合, 不是碍事的场合】: 平时要躲的那 0.7~0.8 秒
            # 判据延迟(见 wait_forte_full 的说明), 在这里正好就是我们想要的"再拖一点"
            self.wait_qing_forte(qing, tag='qingE2wait')
        return hold_since

    def den_ee_into_r(self, tag='denEER'):
        """达妮娅: 黑强化E 和黑大招键【一起连发】, 发到大招的演出开始。

        见 den_ee_r2_q 的说明。判据是"队伍 HUD 掉下去 = 演出开始", 跟 fire_lib 一样 ——
        这一格【没有前一段演出挡着】(前面是普攻), 所以那个判据是干净的, 不像清宵
        天钧荡煞之后那一处要绕开(见 fire_lib_through_anim)。

        Returns: 大招有没有真的放出去。
        """
        start = time.time()
        n = 0
        while self.time_elapsed_accounting_for_freeze(start) < self.S_DEN_EER_WINDOW:
            self.send_resonance_key()
            self.send_liberation_key()
            n += 1
            self.task.next_frame()
            try:
                on_hud = bool(self.task.in_team()[0])
            except Exception:
                on_hud = True
            if not on_hud:
                self.record_resonance_use()
                self.record_liberation_use()
                self.add_freeze_duration(start, time.time() - start)
                self.macro_mark(f'{tag}_fired(x{n},{time.time() - start:.2f}s)')
                return True
            self.sleep(self.S_DEN_EER_INTERVAL, check_combat=False)
        self.record_resonance_use()
        self.macro_mark(f'{tag}_NOFIRE(x{n},{time.time() - start:.2f}s)')
        return False

    def den_fire_r2(self):
        """把黑大招放出去。【退出条件是"真的放出去了", 不是试几次】。

        (用户 2026-08-22: "有时候达妮娅EE打完R能量不够, 那么就继续A有E放E,
         一定要确保两件事: R放了和协奏值满了才切清宵")
        大招是能量门控, 而能量靠打和放技能攒 —— 所以重试的间隙【必须在输出】,
        干等一秒攒不到任何东西。
        """
        # 【先记一笔"黑大招解锁没有"】(2026-09-07 加): 实机见过连试 6 次、10 秒
        # 全是 denR2_NOFIRE 的轮次, 而 attack_until_lib 报的是 lit(能量环亮着) ——
        # 那两件事不是一回事。**黑大招要共形能量满 100 才解锁**(帧表: 黑强化E2
        # 给 40, 黑A/黑重击打中也给), 能量环亮只说明大招能量够。
        # Labels.denia_end_lib 是"黑大招图标"的模板(原版就靠它区分两发大招):
        #   icon=True  -> 已解锁, 那 NOFIRE 就是键被动画吞了/发晚了;
        #   icon=False -> 共形不够, 【往上游查那两发 E 打中没有】, 在这里怎么重试都白搭
        try:
            end_lib = bool(self.task.find_one(Labels.denia_end_lib))
        except Exception:
            end_lib = None
        self.macro_mark(f'denR2icon({end_lib})')
        fired = False
        attempt = 0
        retry_start = time.time()
        while self.time_elapsed_accounting_for_freeze(retry_start) < self.S_DEN_R2_CAP:
            # 【先看大招亮没亮, 亮了才发】: 对着没能量的大招连按 25 下 R 要花 1.2 秒,
            # 那段时间本来可以拿去攒能量
            ready = attempt == 0 and not self.DEN_R2_CHECK_LIT_FIRST
            if not ready:
                try:
                    ready = bool(self.liberation_available())
                except Exception:
                    ready = True      # 读不到就照发, 别因为读屏失败把大招丢了
            if ready:
                attempt += 1
                if self.fire_lib(self, tag='denR2' if attempt == 1 else f'denR2r{attempt}'):
                    fired = True
                    break
                self.logger.info(f'denia R2 did not fire (try {attempt}), '
                                 f'attacking + using E, then retrying')
            if self.resonance_available():
                self.spam_key(self.send_resonance_key, self.S_DEN_R2_RETRY_E,
                              tag=f'denR2retryE{attempt}', poke=False)
                self.record_resonance_use()
            # 边打边盯能量环, 亮了当场退出去发 R
            self.attack_until_lib(self, self.S_DEN_R2_RETRY_A, tag=f'denR2waitR{attempt}')
        if fired:
            self.note_lib2()
        else:
            self.logger.warning(
                f'denia R2 never fired in {self.S_DEN_R2_CAP:.1f}s ({attempt} tries) — '
                f'上面那行 denR2icon={end_lib}: False = 共形能量没满(黑大招压根没解锁), '
                f'去查那两发黑强化E 打中没有, 在这里重试是白搭; '
                f'True = 已解锁却发不进去, 那才是时序问题')
        return fired

    def wait_forte_e(self, char, tag='forteE', cap=None, poke=True, interval=None):
        """边打边等【回路条右边那一格的 E 图标亮】= 强化技能准备好了。

        用户 2026-09-06: "特别是回路条右边的识别, 基本上回路条满了它就会亮,
        一般会指代强化攻击或者强化技能已经准备好了"。
        判据 is_e_forte_full() = task.find_e_forte()(二值化后找图), 跟重击那一路
        (is_mouse_forte_full = find_mouse_forte)是同一排的两个格子。

        【到上限也往下走】: 这个图标在连续出招期间常常渲染不出来, 拿它当硬门会白等 ——
        它的价值是"亮了就立刻走", 不是"没亮就不许走"。
        """
        cap = self.FORTE_WAIT_CAP if cap is None else cap
        interval = self.A_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        lit = False
        trace = []
        last_sample = 0.0
        next_click = 0.0
        while self.time_elapsed_accounting_for_freeze(start) < cap:
            self.task.next_frame()
            try:
                lit = bool(char.is_e_forte_full())
            except Exception:
                lit = False
            now = time.time()
            if now - last_sample >= self.FORTE_SAMPLE:
                last_sample = now
                try:
                    bar = bool(char.is_forte_full())
                except Exception:
                    bar = False
                trace.append(f'{now - start:.1f}:e={int(lit)}bar={int(bar)}')
            if lit:
                break
            if poke and now >= next_click:
                self.click()
                n += 1
                next_click = now + interval
        self.macro_mark(f'{tag}({"lit" if lit else "CAP"},A x{n},'
                        f'{time.time() - start:.2f}s)')
        if not lit:
            self.logger.info(f'{tag}: e_forte never lit in {cap:.1f}s ({n} clicks) '
                             f'trace: {" ".join(trace)}')
        return lit
