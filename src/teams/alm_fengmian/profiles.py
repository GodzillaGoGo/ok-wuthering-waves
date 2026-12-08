import os


DEFAULT_PROFILE = 'matrix_tune'
PROFILES = {
    'baseline': dict(aem_f_break=True, lin_f_mode='off'),
    'baseline_nof': dict(aem_f_break=False, lin_f_mode='off'),
    'matrix_tune': dict(
        aem_f_break=True,
        lin_f_mode='rescue',
        lin_con_glow_grace=1.5,
        lin_con_full_confirm=5,
        no_enemy_abort=1.0,
        wave_resume_settle=0.35,
        wave_wait_hud_cap=4.0,
        wave_pause_clock=True,
        aem_human_ee_verify_anim=True,
        aem_human_ee_anim_hide=0.85,
    ),
}
PROFILES['matrix_tune_nof'] = dict(PROFILES['matrix_tune'], aem_f_break=False)


def select_profile(task):
    profile = (getattr(task, '_alm_profile', None)
               or getattr(task, '_custom_team_profile', None)
               or os.getenv('OKWW_ALM_PROFILE')
               or DEFAULT_PROFILE)
    if profile not in PROFILES:
        raise ValueError(f'Unknown profile {profile!r}')
    return profile


def profile_config(task):
    return PROFILES[select_profile(task)]
