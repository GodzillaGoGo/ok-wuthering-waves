"""Timing profiles for the CYB rotation."""

import logging
import os


DEFAULT_PROFILE = 'wheelchair_25s'
PROFILES = {
    DEFAULT_PROFILE: {
        'team_hud_wait': 5.0,
        'f_break': True,
        'target_death_messengers': 3,
        'lib_burst_window_s': 10.8,
        'dm_fallback_s': 2.0,
    },
}
PROFILES['wheelchair_25s_nof'] = {**PROFILES[DEFAULT_PROFILE], 'f_break': False}
PROFILES['strict_2dm'] = {
    **PROFILES[DEFAULT_PROFILE], 'target_death_messengers': 2, 'lib_burst_window_s': 8.2,
}


def select_profile(task):
    profile = (getattr(task, '_cyb_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_CYB_PROFILE')
               or DEFAULT_PROFILE)
    if profile in PROFILES:
        return profile
    logging.getLogger(__name__).warning('Unknown CYB profile %r, using %s', profile, DEFAULT_PROFILE)
    return DEFAULT_PROFILE


def profile_config(task):
    return PROFILES[select_profile(task)]
