import logging
import os


PROFILES = {
    'baseline': {},
    'matrix_tune': {
        'verina': {'max_loops': 3, 'air_attack_s': 0.34, 'ground_attack_s': 0.45,
                   'sanhua_ready_con': 0.35},
        'sanhua': {'detonation_recovery_s': 0.38, 'finisher_con': 0.45,
                   'con_fill_s': 2.8, 'top_up_s': 1.8, 'top_up_step_s': 0.25,
                   'quick_swap_attack_s': 0.4},
        'camellya': {'opener_con': 0.45, 'opener_attack_s': 0.45,
                     'pre_con': 0.84, 'pre_intro_s': 1.1, 'pre_heavy_s': 4.6, 'pre_min_s': 2.0,
                     'fast_con': 0.75, 'fallback_con': 0.82, 'fast_intro_s': 0.45,
                     'fast_heavy_s': 3.0, 'build_attack_s': 1.1, 'build_heavy_s': 4.8,
                     'build_min_s': 2.0, 'burst_topup_s': 3.5,
                     'ephemeral_wait_s': 6.5, 'budding_s': 5.1, 'budding_wall_cap_s': 13.5,
                     'liberation_window_s': 1.8,
                     'empty_forte': '0.03'},
    },
}
logger = logging.getLogger(__name__)


DEFAULT_PROFILE = 'matrix_tune'


def select_profile(task):
    profile = (getattr(task, '_csv_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_CSV_PROFILE')
               or DEFAULT_PROFILE)
    if profile not in PROFILES:
        logger.warning('Unknown CSV profile %r, using %s', profile, DEFAULT_PROFILE)
        return DEFAULT_PROFILE
    return profile


def tuning_for(char):
    if char.is_in_csv:
        return PROFILES[select_profile(char.task)].get(char.name.lower())


def incoming_outro(char):
    if not char.has_intro:
        return None
    outro_from = getattr(char.task, '_csv_last_outro', None)
    if outro_from is None and char.has_sub_dps_intro and tuning_for(char):
        donors = [member.name for member in char.task.chars
                  if member is not None and member is not char and member.is_sub_dps]
        if donors == ['Sanhua']:
            return 'Sanhua'
    return outro_from


def switch_with_outro(char):
    task = char.task
    previous_outro = getattr(task, '_csv_last_outro', None)
    task._csv_last_outro = char.name if char.is_con_full() else None

    # The switcher can detect a full concerto on a later frame and reroute.
    def confirm_outro(_target, has_intro):
        nonlocal previous_outro
        previous_outro = char.name if has_intro else None

    try:
        return char.switch_next_char(post_action=confirm_outro)
    finally:
        task._csv_last_outro = previous_outro
