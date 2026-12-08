import os


DEFAULT_PROFILE = 'baseline'
PROFILES = {
    'baseline': dict(f_break=True),
    'baseline_nof': dict(f_break=False),
}


def select_profile(task):
    profile = (getattr(task, '_alm_lshan_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_ALM_LSHAN_PROFILE')
               or DEFAULT_PROFILE)
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ValueError(f'Unknown profile {profile!r}')
    return profile


def profile_config(task):
    return PROFILES[select_profile(task)]
