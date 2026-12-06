import logging
import os


PROFILES = {
    'baseline': {},
    'wheelchair_25s': {'team_hud_wait': 5.0, 'f_break': True},
    'wheelchair_25s_nof': {'team_hud_wait': 5.0, 'f_break': False},
}
DEFAULT_PROFILE = 'wheelchair_25s'
logger = logging.getLogger(__name__)


def select_profile(task):
    profile = (getattr(task, '_kzs_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_KZS_PROFILE')
               or DEFAULT_PROFILE)
    if profile not in PROFILES:
        logger.warning('Unknown KZS profile %r, using %s', profile, DEFAULT_PROFILE)
        return DEFAULT_PROFILE
    return profile


def tuning_for(char):
    return PROFILES[select_profile(char.task)].get(char.TAG)
