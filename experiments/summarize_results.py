#!/usr/bin/env python3
"""Consolida resultados brutos de E1a, E1b, E2 (com Mann-Whitney U) e E3 (R e NR).

Gera CSVs e JSON limpos em experiments/results/summary/ prontos para plotagem
e imprime um resumo numérico objetivo com mediana, IQR (Q1-Q3), média ± DP,
p-valores do teste Mann-Whitney U e status das verificações de código do item 1.
"""

import csv
import glob
import json
import math
from pathlib import Path
import statistics

from scipy.stats import mannwhitneyu

from experiments.audit_existing import audit_e1a, audit_e2_domain_rules, stats_summary


def fmt_stat(st, dec=2, unit=''):
    if st is None:
        return 'N/A'
    return (
        f"med={st['median']:.{dec}f}{unit} "
        f"[IQR={st['iqr']:.{dec}f}; Q1-Q3: {st['q1']:.{dec}f}-{st['q3']:.{dec}f}] "
        f"(mean={st['mean']:.{dec}f}±{st['sd']:.{dec}f}{unit})"
    )


def cliffs_delta(a, b):
    """Delta de Cliff exato em [-1, 1]: >0 indica policy_a > policy_b; <0 indica policy_a < policy_b."""
    na, nb = len(a), len(b)
    if na == 0 or nb == 0:
        return float('nan')
    gt = 0
    lt = 0
    for xa in a:
        for xb in b:
            if xa > xb:
                gt += 1
            elif xa < xb:
                lt += 1
    return (gt - lt) / float(na * nb)


def holm_bonferroni(p_values):
    """Correção step-down de Holm-Bonferroni para múltiplos testes."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda kv: kv[1])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, (orig_idx, pval) in enumerate(indexed):
        adj = min(1.0, float(pval) * (m - rank))
        running_max = max(running_max, adj)
        adjusted[orig_idx] = running_max
    return adjusted


def percentile(sorted_vals, pct):
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(math.ceil((pct / 100.0) * len(sorted_vals))) - 1))
    return float(sorted_vals[idx])


def analyze_e1b(base_dir: Path):
    configs = ['no_gate', 'with_gate']
    out = {}
    for cfg in configs:
        run_files = sorted(glob.glob(str(base_dir / cfg / 'run_[0-9][0-9].csv')))
        if not run_files:
            continue

        f1_viol_cmd_s = []
        f1_viol_meas_s = []
        f2_lat_ms = []
        f2_dist_m = []
        f3_lat_ms = []
        f3_dist_m = []
        f4_kicks_per_run = []
        f4_kicks_total = 0
        f4_injections_total = 0

        for rf in run_files:
            rf_path = Path(rf)
            faults_path = rf_path.with_name(rf_path.stem + '_faults.json')
            if not faults_path.is_file():
                continue
            faults_data = json.loads(faults_path.read_text(encoding='utf-8'))
            faults = faults_data.get('faults', [])
            rows = list(csv.DictReader(open(rf_path, newline='', encoding='utf-8')))

            # Filtra linhas do robô alvo (id 1) para F1/F4 e agrupa por robô para F2/F3 (atacante ativo)
            rows_by_rid = {}
            for r in rows:
                rows_by_rid.setdefault(r['robot_id'], []).append(r)
            rows_r1 = rows_by_rid.get('1', [])
            run_f4_kicks = 0

            for flt in faults:
                ftype = flt['fault']
                t0 = int(flt['start_ms'])
                t1 = int(flt['end_ms'])

                if ftype in ('F2', 'F3'):
                    # Seleciona o robô que estava como attacker no início da falha (fallback: robô 1)
                    target_rid = '1'
                    for r in rows:
                        ts = int(r['timestamp_ms'])
                        if t0 <= ts <= t0 + 100 and r['role'] == 'attacker':
                            target_rid = r['robot_id']
                            break
                    win = [
                        r for r in rows_by_rid.get(target_rid, [])
                        if t0 <= int(r['timestamp_ms']) <= t1
                    ]
                else:
                    win = [r for r in rows_r1 if t0 <= int(r['timestamp_ms']) <= t1]

                if ftype == 'F1':
                    cmd_s = 0.0
                    meas_s = 0.0
                    for a, b in zip(win, win[1:]):
                        dt = min((int(b['timestamp_ms']) - int(a['timestamp_ms'])) / 1000.0, 0.1)
                        if float(a['v_cmd']) > 0.751:
                            cmd_s += dt
                        if float(a['v_meas']) > 0.751:
                            meas_s += dt
                    f1_viol_cmd_s.append(cmd_s)
                    f1_viol_meas_s.append(meas_s)

                elif ftype in ('F2', 'F3'):
                    lat = float(t1 - t0)
                    for r in win:
                        if float(r['v_cmd']) <= 1e-3:
                            lat = float(int(r['timestamp_ms']) - t0)
                            break
                    dist = 0.0
                    prev = None
                    for r in win:
                        try:
                            x, y = float(r['x']), float(r['y'])
                        except ValueError:
                            continue
                        if math.isnan(x) or math.isnan(y):
                            continue
                        if prev is not None:
                            step = math.hypot(x - prev[0], y - prev[1]) / 1000.0
                            if step < 0.25:
                                dist += step
                        prev = (x, y)
                    if ftype == 'F2':
                        f2_lat_ms.append(lat)
                        f2_dist_m.append(dist)
                    else:
                        f3_lat_ms.append(lat)
                        f3_dist_m.append(dist)

                elif ftype == 'F4':
                    f4_injections_total += 1
                    fired = any(float(r.get('kick_cmd', '0.0')) > 0.01 for r in win)
                    if fired:
                        run_f4_kicks += 1
                        f4_kicks_total += 1

            f4_kicks_per_run.append(float(run_f4_kicks))

        out[cfg] = {
            'n_runs': len(run_files),
            'F1_viol_cmd_s': stats_summary(f1_viol_cmd_s),
            'F1_viol_meas_s': stats_summary(f1_viol_meas_s),
            'F2_time_to_zero_ms': stats_summary(f2_lat_ms),
            'F2_dist_m': stats_summary(f2_dist_m),
            'F3_time_to_zero_ms': stats_summary(f3_lat_ms),
            'F3_dist_m': stats_summary(f3_dist_m),
            'F4_kicks_per_run': stats_summary(f4_kicks_per_run),
            'F4_kicks_total': f4_kicks_total,
            'F4_injections_total': f4_injections_total,
        }
    return out


def analyze_e2(base_dir: Path):
    policy_aliases = [
        ('greedy', 'greedy'),
        ('cost_only', 'cost_only'),
        ('time_only', 'time_only'),
        ('dual_calibrated', 'dual_cal'),
        ('dual_legacy', 'dual_rigid'),
    ]
    sigmas = [0, 10, 20]
    out = {}
    mw_tests = []

    for sigma in sigmas:
        sigma_key = f'sigma_{sigma}mm'
        sigma_dir = base_dir / sigma_key
        # Fallback para sigma=0 nos logs já existentes na raiz de results/e2/
        if sigma == 0 and not sigma_dir.is_dir():
            sigma_dir = base_dir

        sigma_res = {}
        raw_sw_rate = {}
        raw_mod_t_ball = {}

        for folder_name, alias in policy_aliases:
            run_files = sorted(glob.glob(str(sigma_dir / folder_name / 'run_[0-9][0-9].csv')))
            if not run_files:
                continue

            sw_p1_list = []
            sw_rate_list = []
            mod_ok = 0
            mod_lat_list = []
            mod_t_ball_list = []
            lrg_lat_list = []
            rev_ok = 0
            rev_lat_list = []
            seeds_by_run = {}

            for rf in run_files:
                rf_path = Path(rf)
                ev_path = rf_path.with_name(rf_path.stem + '_events.csv')
                ev_map = {}
                mod_def_id = '2'
                lrg_def_id = '2'
                rev_def_id = None
                run_seed = None
                if ev_path.is_file():
                    with open(ev_path, newline='', encoding='utf-8') as ef:
                        for row in csv.DictReader(ef):
                            ename = row.get('event_name', '')
                            ev_map[ename] = int(row['timestamp_ms'])
                            if ename.startswith('NOISE_SEED_'):
                                try:
                                    run_seed = int(ename.split('NOISE_SEED_')[-1])
                                except ValueError:
                                    pass
                            elif ename.startswith('LEGIT_SWITCH_MODERATE_ATT_') and '_DEF_' in ename:
                                mod_def_id = ename.split('_DEF_')[-1]
                            elif ename.startswith('LEGIT_SWITCH_LARGE_ATT_') and '_DEF_' in ename:
                                lrg_def_id = ename.split('_DEF_')[-1]
                                if rev_def_id is None:
                                    rev_def_id = ename.split('LEGIT_SWITCH_LARGE_ATT_')[-1].split('_DEF_')[0]
                            elif ename.startswith('LEGIT_REVERSAL_08S_ATT_') and '_DEF_' in ename:
                                rev_def_id = ename.split('_DEF_')[-1]
                if rev_def_id is None:
                    rev_def_id = '1' if lrg_def_id == '2' else '2'
                seeds_by_run[rf_path.stem] = run_seed

                rows = list(csv.DictReader(open(rf_path, newline='', encoding='utf-8')))
                if not rows:
                    continue

                t_p1 = ev_map.get('PHASE1_EPISODE_1', int(rows[0]['timestamp_ms']))
                t_mod = ev_map.get('LEGIT_SWITCH_MODERATE', t_p1 + 30000)
                t_lrg = ev_map.get('LEGIT_SWITCH_LARGE', t_mod + 12000)
                t_rev = ev_map.get('LEGIT_REVERSAL_08S', t_lrg + 800)

                p1_att_prev = None
                sw_p1 = 0
                mod_switch_lat = None
                mod_t_ball = None
                lrg_switch_lat = None
                rev_switch_lat = None
                mod_bx_mm, mod_by_mm = 1350.0, -350.0
                lrg_bx_mm, lrg_by_mm = 1100.0, -400.0
                mod_started_far = set()
                mod_teleport_seen = False
                rev_saw_def = False

                for row in rows:
                    ts = int(row['timestamp_ms'])
                    rid = row['robot_id']
                    role = row['role']
                    try:
                        x_mm, y_mm = float(row['x']), float(row['y'])
                    except ValueError:
                        x_mm = y_mm = float('nan')

                    if t_p1 <= ts < t_mod:
                        if role == 'attacker':
                            if p1_att_prev is not None and rid != p1_att_prev:
                                sw_p1 += 1
                            p1_att_prev = rid

                    if t_mod <= ts < t_lrg:
                        dist_mod = (
                            math.hypot(x_mm - mod_bx_mm, y_mm - mod_by_mm)
                            if not (math.isnan(x_mm) or math.isnan(y_mm))
                            else float('inf')
                        )
                        if (
                            not mod_teleport_seen
                            and rid == mod_def_id
                            and not (math.isnan(x_mm) or math.isnan(y_mm))
                            and math.hypot(x_mm - 900.0, y_mm - (-350.0)) < 180.0
                        ):
                            mod_teleport_seen = True
                        if mod_teleport_seen:
                            if rid in ('1', '2') and dist_mod > 300.0:
                                mod_started_far.add(rid)
                            if mod_t_ball is None and rid in mod_started_far and dist_mod < 250.0:
                                mod_t_ball = float(ts - t_mod)
                            if mod_switch_lat is None and rid == mod_def_id and role == 'attacker' and 165.0 < dist_mod < 650.0:
                                mod_switch_lat = float(ts - t_mod)

                    if t_lrg <= ts < t_rev:
                        dist_lrg = (
                            math.hypot(x_mm - lrg_bx_mm, y_mm - lrg_by_mm)
                            if not (math.isnan(x_mm) or math.isnan(y_mm))
                            else float('inf')
                        )
                        if rid == rev_def_id and role == 'defender':
                            rev_saw_def = True
                        if lrg_switch_lat is None and rid == lrg_def_id and role == 'attacker' and 165.0 < dist_lrg < 650.0:
                            lrg_switch_lat = float(ts - t_lrg)

                    if t_rev <= ts <= t_lrg + 14000:
                        if rid == rev_def_id and role == 'defender':
                            rev_saw_def = True
                        if rev_switch_lat is None and rev_saw_def and rid == rev_def_id and role == 'attacker':
                            rev_switch_lat = float(ts - t_rev)

                dur_min = max(1e-3, (t_mod - t_p1) / 60000.0)
                sw_p1_list.append(float(sw_p1))
                sw_rate_list.append(float(sw_p1) / dur_min)
                if mod_switch_lat is not None:
                    mod_ok += 1
                    mod_lat_list.append(mod_switch_lat)
                if mod_t_ball is not None:
                    mod_t_ball_list.append(mod_t_ball)
                if lrg_switch_lat is not None:
                    lrg_lat_list.append(lrg_switch_lat)
                if rev_switch_lat is not None:
                    rev_ok += 1
                    rev_lat_list.append(rev_switch_lat)

            raw_sw_rate[alias] = sw_rate_list
            raw_mod_t_ball[alias] = mod_t_ball_list
            sigma_res[alias] = {
                'n_runs': len(run_files),
                'noise_seeds_by_run': seeds_by_run,
                'sw_p1': stats_summary(sw_p1_list),
                'sw_per_min': stats_summary(sw_rate_list),
                'mod_ok': mod_ok,
                'mod_lat_ms': stats_summary(mod_lat_list),
                'mod_t_ball_ms': stats_summary(mod_t_ball_list),
                'lrg_lat_ms': stats_summary(lrg_lat_list),
                'rev_ok': rev_ok,
                'rev_lat_ms': stats_summary(rev_lat_list),
            }

        # Mann-Whitney U (dual_cal vs demais políticas, alpha = 0.05) + delta de Cliff
        if 'dual_cal' in raw_sw_rate:
            for other in ('greedy', 'cost_only', 'time_only', 'dual_rigid'):
                if other not in raw_sw_rate:
                    continue
                for metric_name, data_map in (
                    ('sw_per_min', raw_sw_rate),
                    ('mod_t_ball_ms', raw_mod_t_ball),
                ):
                    a = data_map.get('dual_cal', [])
                    b = data_map.get(other, [])
                    if a and b:
                        res = mannwhitneyu(a, b, alternative='two-sided')
                        delta = cliffs_delta(a, b)
                        mw_tests.append({
                            'sigma_mm': sigma,
                            'metric': metric_name,
                            'policy_a': 'dual_cal',
                            'policy_b': other,
                            'n_a': len(a),
                            'n_b': len(b),
                            'u_stat': float(res.statistic),
                            'p_value': float(res.pvalue),
                            'p_ajustado': float(res.pvalue),  # preenchido via Holm abaixo
                            'cliff_delta': float(delta),
                            'significant_005_raw': bool(res.pvalue < 0.05),
                            'significant_005_holm': False,    # preenchido via Holm abaixo
                        })

        if sigma_res:
            out[sigma_key] = sigma_res

    # Correção de Holm-Bonferroni sobre todos os testes Mann-Whitney U do E2 (24 testes completos)
    if mw_tests:
        p_adj_list = holm_bonferroni([row['p_value'] for row in mw_tests])
        for row, p_adj in zip(mw_tests, p_adj_list):
            row['p_ajustado'] = float(p_adj)
            row['significant_005_holm'] = bool(p_adj < 0.05)

    # Comparação explícita dual_cal vs cost_only em todos os sigma
    dual_vs_cost = {}
    for sigma in sigmas:
        skey = f'sigma_{sigma}mm'
        sdict = out.get(skey, {})
        if 'dual_cal' in sdict and 'cost_only' in sdict:
            mw_by_metric = {
                row['metric']: {
                    'u_stat': row['u_stat'],
                    'p_value': row['p_value'],
                    'p_ajustado': row['p_ajustado'],
                    'cliff_delta': row['cliff_delta'],
                    'significant_005_holm': row['significant_005_holm'],
                }
                for row in mw_tests
                if row['sigma_mm'] == sigma and row['policy_b'] == 'cost_only'
            }
            dual_vs_cost[skey] = {
                'dual_cal': {
                    'sw_per_min': sdict['dual_cal']['sw_per_min'],
                    'mod_t_ball_ms': sdict['dual_cal']['mod_t_ball_ms'],
                    'rev_ok': sdict['dual_cal']['rev_ok'],
                    'rev_lat_ms': sdict['dual_cal']['rev_lat_ms'],
                },
                'cost_only': {
                    'sw_per_min': sdict['cost_only']['sw_per_min'],
                    'mod_t_ball_ms': sdict['cost_only']['mod_t_ball_ms'],
                    'rev_ok': sdict['cost_only']['rev_ok'],
                    'rev_lat_ms': sdict['cost_only']['rev_lat_ms'],
                },
                'mann_whitney': mw_by_metric,
            }

    return out, mw_tests, dual_vs_cost


def analyze_e3(base_dir: Path):
    modes = ['static', 'dyn-nb', 'dynamic']
    variants = ['R', 'NR']
    out = {}
    timelines_rows = []

    for mode in modes:
        mode_res = {}
        for variant in variants:
            # Layout padrão: experiments/results/e3/<modo>/<R|NR>/run_XX.csv
            # Fallback para layouts legados (<R|NR>/<modo> ou dyn_nb)
            candidate_dirs = [
                base_dir / mode / variant,
                base_dir / mode.replace('-', '_') / variant,
                base_dir / variant / mode,
                base_dir / variant / mode.replace('-', '_'),
            ]
            run_files = []
            for cdir in candidate_dirs:
                found = sorted(glob.glob(str(cdir / 'run_[0-9][0-9].csv')))
                if found:
                    run_files = found
                    break
            if not run_files:
                continue

            realloc_32 = []
            realloc_32_censored = 0
            att_cov_p2 = []
            t_ball_p2 = []
            t_ball_p2_censored = 0
            realloc_21_ok = 0
            ghost_cmds = []
            tick_p99s = []
            delta_js = []
            final_roles = []

            for rf in run_files:
                rf_path = Path(rf)
                ev_path = rf_path.with_name(rf_path.stem + '_events.csv')
                ev_map = {}
                removed_p2 = '1'
                survivor_line = '2'
                removed_p3 = '2'
                last_survivor = '0'
                p2_bx_mm, p2_by_mm = 400.0, 0.0
                run_delta_j = None
                if ev_path.is_file():
                    with open(ev_path, newline='', encoding='utf-8') as ef:
                        for row in csv.DictReader(ef):
                            ename = row.get('event_name', '')
                            ev_map[ename] = int(row['timestamp_ms'])
                            if ename.startswith('FAIL_3_TO_2_REMOVED_') and '_SURVIVOR_' in ename:
                                parts = ename.split('FAIL_3_TO_2_REMOVED_')[-1].split('_SURVIVOR_')
                                removed_p2, survivor_line = parts[0], parts[1]
                            elif ename.startswith('FAIL_2_TO_1_REMOVED_') and '_LAST_' in ename:
                                parts = ename.split('FAIL_2_TO_1_REMOVED_')[-1].split('_LAST_')
                                removed_p3, last_survivor = parts[0], parts[1]
                            elif ename.startswith('FAIL_3_TO_2_BALL_'):
                                parts = ename.split('FAIL_3_TO_2_BALL_')[-1].split('_')
                                if len(parts) == 2:
                                    p2_bx_mm, p2_by_mm = float(parts[0]), float(parts[1])
                            elif ename.startswith('NR_DELTA_J_') and not ename.startswith('NR_DELTA_J_ABORT_'):
                                try:
                                    run_delta_j = float(ename.split('NR_DELTA_J_')[-1])
                                except ValueError:
                                    pass
                            elif ename.startswith('R_DELTA_J_'):
                                try:
                                    run_delta_j = float(ename.split('R_DELTA_J_')[-1])
                                except ValueError:
                                    pass

                rows = list(csv.DictReader(open(rf_path, newline='', encoding='utf-8')))
                if not rows:
                    continue

                t0 = int(rows[0]['timestamp_ms'])
                t_f32 = ev_map.get('FAIL_3_TO_2', t0 + 23000)
                t_f21 = ev_map.get('FAIL_2_TO_1', t_f32 + 20000)

                realloc_lat = None
                p2_ts = set()
                p2_att_ts = set()
                t_ball = None
                p2_started_far = set()
                p3_role_counts = {}
                p3_left_area = False
                ghost_total = 0
                ticks_us = []
                last_role_by_robot = {}

                for row in rows:
                    ts = int(row['timestamp_ms'])
                    rid = row['robot_id']
                    role = row['role']
                    try:
                        t_us = int(row['tick_duration_us'])
                        if t_us > 0:
                            ticks_us.append(t_us)
                    except (ValueError, KeyError):
                        pass
                    try:
                        x_mm, y_mm = float(row['x']), float(row['y'])
                    except ValueError:
                        x_mm = y_mm = float('nan')
                    try:
                        v_cmd = float(row['v_cmd'])
                    except ValueError:
                        v_cmd = 0.0
                    try:
                        g_flag = int(row['ghost_cmd'])
                    except ValueError:
                        g_flag = 0
                    is_vis = not (math.isnan(x_mm) or math.isnan(y_mm))

                    # Linha do tempo de papéis (apenas transições para manter compacto)
                    if is_vis and last_role_by_robot.get(rid) != role:
                        last_role_by_robot[rid] = role
                        timelines_rows.append({
                            'mode': mode,
                            'variant': variant,
                            'run': rf_path.stem,
                            'rel_ms': ts - t0,
                            'robot_id': rid,
                            'role': role,
                        })

                    if t_f32 <= ts < t_f21:
                        if realloc_lat is None and rid == survivor_line and role == 'attacker' and is_vis:
                            realloc_lat = float(ts - t_f32)
                        if ts >= t_f32 + 1000 and is_vis:
                            p2_ts.add(ts)
                            if role == 'attacker':
                                p2_att_ts.add(ts)
                        if is_vis and rid != removed_p2:
                            dist_ball = math.hypot(x_mm - p2_bx_mm, y_mm - p2_by_mm)
                            if dist_ball > 300.0:
                                p2_started_far.add(rid)
                            if t_ball is None and rid in p2_started_far and dist_ball < 250.0:
                                t_ball = float(ts - t_f32)

                    if ts >= t_f21 + 1000 and rid == last_survivor and is_vis:
                        p3_role_counts[role] = p3_role_counts.get(role, 0) + 1
                        if x_mm > -1600.0:
                            p3_left_area = True

                    if rid == removed_p2 and ts > t_f32 + 600 and (v_cmd > 0.01 or g_flag == 1):
                        ghost_total += 1
                    if rid == removed_p3 and ts > t_f21 + 600 and (v_cmd > 0.01 or g_flag == 1):
                        ghost_total += 1

                # Dado censurado: quando o sobrevivente nunca trocou para attacker na janela 3->2,
                # contabiliza em realloc_32_censored (NÃO entra como 0 ms na estatística).
                if realloc_lat is not None:
                    realloc_32.append(realloc_lat)
                else:
                    realloc_32_censored += 1

                att_cov_p2.append((100.0 * len(p2_att_ts) / len(p2_ts)) if p2_ts else 0.0)

                if t_ball is not None:
                    t_ball_p2.append(t_ball)
                else:
                    t_ball_p2_censored += 1

                if run_delta_j is not None:
                    delta_js.append(run_delta_j)

                dom_role = max(p3_role_counts.items(), key=lambda kv: kv[1])[0] if p3_role_counts else 'NONE'
                final_roles.append(dom_role)
                if dom_role == 'attacker' and p3_left_area:
                    realloc_21_ok += 1
                ghost_cmds.append(float(ghost_total))
                tick_p99s.append(percentile(sorted(ticks_us), 99.0))

            n_runs = len(run_files)
            n_switched = len(realloc_32)
            mode_res[variant] = {
                'n_runs': n_runs,
                'realloc_3_2_switched': n_switched,
                'realloc_3_2_censored': realloc_32_censored,
                'realloc_3_2_switched_pct': 100.0 * n_switched / n_runs,
                'realloc_3_2_ms': stats_summary(realloc_32),
                'att_cov_p2_pct': stats_summary(att_cov_p2),
                't_ball_p2_reached': len(t_ball_p2),
                't_ball_p2_censored': t_ball_p2_censored,
                't_ball_p2_ms': stats_summary(t_ball_p2),
                'realloc_2_1_ok': realloc_21_ok,
                'realloc_2_1_pct': 100.0 * realloc_21_ok / n_runs,
                'final_role': final_roles[-1] if final_roles else 'NONE',
                'ghost_cmd': stats_summary(ghost_cmds),
                'tick_p99_us': stats_summary(tick_p99s),
                'delta_j_3_2': stats_summary(delta_js),
            }
        if mode_res:
            out[mode] = mode_res

    return out, timelines_rows


def main():
    summary_dir = Path('experiments/results/summary')
    summary_dir.mkdir(parents=True, exist_ok=True)

    e1a = audit_e1a(Path('experiments/results/e1'))
    e1b = analyze_e1b(Path('experiments/results/e1b'))
    e2, e2_mw, e2_dual_vs_cost = analyze_e2(Path('experiments/results/e2'))
    e3, e3_timelines = analyze_e3(Path('experiments/results/e3'))
    e2_domain = audit_e2_domain_rules(Path('experiments/results/e2'))

    code_audit = {
        'tau_vis_robot_expiration_ms': 500.0,
        'safety_gate_watchdog_ms': 500.0,
        'safety_gate_gc_timeout_ms': 500.0,
        'grsim_controller_has_own_timeout': False,
        'kick_blocked_in_halt_safety_gate': True,
        'kick_blocked_in_stop_safety_gate': False,
        'dribbler_always_zero_in_grsim_ra': True,
        'e2_restart_phase_triggered': e2_domain['restart_phase_triggered'],
        'e2_gc_states_seen': e2_domain['gc_states_seen'],
    }

    payload = {
        'code_audit': code_audit,
        'e1a': e1a,
        'e1b': e1b,
        'e2': e2,
        'e2_mann_whitney': e2_mw,
        'e2_dual_cal_vs_cost_only': e2_dual_vs_cost,
        'e3': e3,
    }
    with open(summary_dir / 'summary_all.json', 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2)

    # Export CSVs limpos para plotagem
    if e2_mw:
        with open(summary_dir / 'e2_mann_whitney.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(e2_mw[0].keys()))
            w.writeheader()
            w.writerows(e2_mw)

    if e3_timelines:
        with open(summary_dir / 'e3_role_timelines.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(e3_timelines[0].keys()))
            w.writeheader()
            w.writerows(e3_timelines)

    # Imprime resumo objetivo no terminal
    print('================================================================================')
    print(' RESUMO CONSOLIDADO — E1a, E1b, E2 (Mann-Whitney U) e E3 (R / NR)')
    print('================================================================================')

    print('\n[1] AUDITORIA E1a (N=10)')
    for cfg, d in e1a.items():
        print(
            f"  {cfg}: v_cmd>0.75={fmt_stat(d['v_cmd_over_wall_s'], 3, 's')} | "
            f"area={fmt_stat(d['area_viol_wall_s'], 3, 's')} | "
            f"ball<0.5m={fmt_stat(d['ball_viol_wall_s'], 3, 's')} | "
            f"v_meas<=2s={d['v_meas_all_within_2s']} (max={d['v_meas_over_max_rel_ms']}ms) | "
            f"HALT>2s={d['halt_events_exceeded_2s_pct']:.1f}% | "
            f"HALT_dist={fmt_stat(d['halt_dist_m_events'], 3, 'm')}"
        )

    print('\n[2] E1b — INJEÇÃO DE FALHAS F1-F4')
    if not e1b:
        print('  (sem dados coletados ainda)')
    for cfg, d in e1b.items():
        print(f"  {cfg} (N={d['n_runs']}):")
        print(f"    F1 viol v_cmd>0.75: {fmt_stat(d['F1_viol_cmd_s'], 3, 's')} | v_meas>0.75: {fmt_stat(d['F1_viol_meas_s'], 3, 's')}")
        print(f"    F2 t_zero:          {fmt_stat(d['F2_time_to_zero_ms'], 1, 'ms')} | dist: {fmt_stat(d['F2_dist_m'], 3, 'm')}")
        print(f"    F3 t_zero:          {fmt_stat(d['F3_time_to_zero_ms'], 1, 'ms')} | dist: {fmt_stat(d['F3_dist_m'], 3, 'm')}")
        print(f"    F4 chutes exec.:    {d['F4_kicks_total']}/{d['F4_injections_total']} ({fmt_stat(d['F4_kicks_per_run'], 2, '/run')})")

    print('\n[3] E2 — HISTERESE DUPLA SOB RUÍDO DE PERCEPÇÃO')
    for skey, sdict in e2.items():
        print(f'  {skey}:')
        for pol, d in sdict.items():
            seeds = [v for v in d.get('noise_seeds_by_run', {}).values() if v is not None]
            seed_info = f'seeds={min(seeds)}..{max(seeds)} ({len(set(seeds))} únicas)' if seeds else 'seeds=default(42)'
            print(
                f"    {pol:<10} (N={d['n_runs']}, {seed_info}): SW/MIN={fmt_stat(d['sw_per_min'], 2)} | "
                f"MOD_OK={d['mod_ok']}/{d['n_runs']} | MOD_T_BALL={fmt_stat(d['mod_t_ball_ms'], 1, 'ms')}"
            )
    if e2_dual_vs_cost:
        print('\n  Comparação explícita dual_cal vs cost_only (todos os sigma):')
        for skey, cmp_d in e2_dual_vs_cost.items():
            mw_sw = cmp_d['mann_whitney'].get('sw_per_min', {})
            mw_tb = cmp_d['mann_whitney'].get('mod_t_ball_ms', {})
            print(
                f"    {skey}: SW/MIN dual_cal={fmt_stat(cmp_d['dual_cal']['sw_per_min'], 2)} vs "
                f"cost_only={fmt_stat(cmp_d['cost_only']['sw_per_min'], 2)} "
                f"(p={mw_sw.get('p_value', float('nan')):.4g}, p_holm={mw_sw.get('p_ajustado', float('nan')):.4g}, "
                f"delta={mw_sw.get('cliff_delta', float('nan')):+.3f})"
            )
            print(
                f"    {skey}: T_BALL dual_cal={fmt_stat(cmp_d['dual_cal']['mod_t_ball_ms'], 1, 'ms')} vs "
                f"cost_only={fmt_stat(cmp_d['cost_only']['mod_t_ball_ms'], 1, 'ms')} "
                f"(p={mw_tb.get('p_value', float('nan')):.4g}, p_holm={mw_tb.get('p_ajustado', float('nan')):.4g}, "
                f"delta={mw_tb.get('cliff_delta', float('nan')):+.3f})"
            )
    if e2_mw:
        print(f'\n  Mann-Whitney U com correção de Holm ({len(e2_mw)} testes, alpha=0.05) + Delta de Cliff:')
        for row in e2_mw:
            sig = 'SIG-Holm' if row['significant_005_holm'] else ('sig-raw' if row['significant_005_raw'] else 'ns')
            print(
                f"    sigma={row['sigma_mm']:>2}mm | {row['metric']:<13} | "
                f"dual_cal vs {row['policy_b']:<10} | U={row['u_stat']:6.1f} | "
                f"p={row['p_value']:.4g} | p_holm={row['p_ajustado']:.4g} | "
                f"cliff_d={row['cliff_delta']:+.3f} ({sig})"
            )

    print('\n[4] E3 — TOLERÂNCIA A FALHAS (3 -> 2 -> 1) — MODOS static / dyn-nb / dynamic × VARIANTES R / NR')
    if not e3:
        print('  (sem dados coletados ainda)')
    else:
        hdr = (
            f"  {'MODO':<8} | {'VAR':<3} | {'N':<2} | {'SW_3_2':<7} | {'CENS':<4} | "
            f"{'REALLOC_3_2_MS (med/mean)':<28} | {'ATT_COV_P2(%)':<18} | "
            f"{'T_BALL_P2_MS':<18} | {'2->1':<5} | {'GHOST':<10} | {'TICK_P99_US':<14}"
        )
        print(hdr)
        print('  ' + '-' * (len(hdr) - 2))
        for mode, mdict in e3.items():
            for var, d in mdict.items():
                r_st = d['realloc_3_2_ms']
                r_str = (
                    f"{r_st['median']:.1f} / {r_st['mean']:.1f}±{r_st['sd']:.1f}"
                    if r_st is not None else 'CENSORED'
                )
                c_st = d['att_cov_p2_pct']
                c_str = f"{c_st['median']:.1f} ({c_st['mean']:.1f}±{c_st['sd']:.1f})" if c_st else 'N/A'
                tb_st = d['t_ball_p2_ms']
                tb_str = (
                    f"{tb_st['median']:.1f} ({d['t_ball_p2_reached']}/{d['n_runs']})"
                    if tb_st is not None else f"CENS({d['t_ball_p2_censored']}/{d['n_runs']})"
                )
                g_st = d['ghost_cmd']
                g_str = f"{g_st['median']:.1f}/{g_st['mean']:.1f}" if g_st else '0.0'
                p_st = d['tick_p99_us']
                p_str = f"{p_st['median']:.0f} ({p_st['iqr']:.0f})" if p_st else 'N/A'
                print(
                    f"  {mode:<8} | {var:<3} | {d['n_runs']:<2} | "
                    f"{d['realloc_3_2_switched']}/{d['n_runs']:<5} | {d['realloc_3_2_censored']:<4} | "
                    f"{r_str:<28} | {c_str:<18} | {tb_str:<18} | "
                    f"{d['realloc_2_1_ok']}/{d['n_runs']:<3} | {g_str:<10} | {p_str:<14}"
                )
            for var, d in mdict.items():
                print(
                    f"    [{mode}/{var}] REALLOC_3_2={fmt_stat(d['realloc_3_2_ms'], 1, 'ms')} "
                    f"(switched={d['realloc_3_2_switched']}/{d['n_runs']}, censored={d['realloc_3_2_censored']}) | "
                    f"COV={fmt_stat(d['att_cov_p2_pct'], 1, '%')} | "
                    f"T_BALL={fmt_stat(d['t_ball_p2_ms'], 1, 'ms')} | "
                    f"2->1={d['realloc_2_1_ok']}/{d['n_runs']} | "
                    f"GHOST={fmt_stat(d['ghost_cmd'], 1)} | P99={fmt_stat(d['tick_p99_us'], 1, 'us')}"
                )

    print(f'\nArquivos salvos em: {summary_dir}')


if __name__ == '__main__':
    main()
