import os


DEFAULT_PROFILE = 'lshan_verina'
PROFILES = {
    DEFAULT_PROFILE: dict(
        f_break=True,
        ver_intro_air_s=1.15,
        ver_air_click_interval=0.14,
        ver_e_cap=1.20,
        ver_q_window=0.60,
        ver_r_window=1.10,
        ver_fill_rounds=2,
        ver_fill_cap=4.50,
        ver_air_attack_s=0.32,
        ver_ground_attack_s=0.20,
        to_ver_time_out=4.00,
    ),
}
PROFILES['lshan_verina_nof'] = dict(PROFILES[DEFAULT_PROFILE], f_break=False)


def select_profile(task):
    profile = (getattr(task, '_fkw_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_FKW_PROFILE')
               or DEFAULT_PROFILE)
    if profile not in PROFILES:
        raise ValueError(f'Unknown profile {profile!r}')
    return profile


def profile_config(task):
    return PROFILES[select_profile(task)]
