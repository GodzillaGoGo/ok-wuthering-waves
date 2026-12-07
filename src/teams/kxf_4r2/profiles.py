import os


DEFAULT_PROFILE = 'matrix_tune'
PROFILES = {
    'baseline': dict(f_break=True),
    'baseline_nof': dict(f_break=False),
    DEFAULT_PROFILE: dict(
        f_break=True,
        fleur_ee_cd_fix=True,
        fleur_ee_min_s=0.90,
        fleur_ee_cd_max_white=0.12,
        r_form_retry=True,
        wipe_abort=True,
        hud_trace=True,
        rover_a_clicks_2_loop=8,
        rover_forte_cap=0.48,
        rover_lib_retry_cap=1.65,
        ciac_forte_cap=2.20,
        cart_transform_cd_s=24.5,
        tail_a_to_switch_no_transform=1.45,
        lib_big_wait_cap=5.20,
        guard_fleur_r2_ready=True,
        tail_transform_require_ready=True,
    ),
}
PROFILES['matrix_tune_nof'] = dict(PROFILES['matrix_tune'], f_break=False)


def select_profile(task):
    profile = (getattr(task, '_kxf_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_KXF_PROFILE')
               or DEFAULT_PROFILE)
    if profile not in PROFILES:
        raise ValueError(f'Unknown profile {profile!r}')
    return profile


def profile_config(task):
    return PROFILES[select_profile(task)]
