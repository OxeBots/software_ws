#!/usr/bin/env python3
"""Auditoria dos logs existentes de E1a, E2 e E3.

Calcula:
  - E1a: conversao de amostras para segundos e fracao (%) do periodo para
    v_cmd > 0.75 m/s, v_meas > 0.75 m/s, intrusao de area e bola < 0.5 m;
    verificacao se 100% de v_meas > 0.75 m/s ocorre dentro da janela de 2 s;
    fracao (%) de eventos HALT > 2 s e distancia percorrida (m) apos HALT;
    analise causal de por que B tem mais intrusao de area que A.
  - E2: verificacao de fases (nenhum reinicio -> locked_kicker nao dispara)
    e estatisticas basicas dos logs existentes (sigma=0 mm).
  - E3: verificacao basica dos logs existentes.
"""

import csv
import glob
import json
import math
from pathlib import Path
import statistics


def stats_summary(vals):
    if not vals:
        return None
    s = sorted(float(v) for v in vals)
    n = len(s)
    med = statistics.median(s)
    if n >= 4:
        qs = statistics.quantiles(s, n=4, method='inclusive')
        q1, q3 = qs[0], qs[2]
    elif n >= 2:
        q1, q3 = s[0], s[-1]
    else:
        q1 = q3 = s[0]
    mean = statistics.mean(s)
    sd = statistics.stdev(s) if n > 1 else 0.0
    return {
        'n': n,
        'median': med,
        'q1': q1,
        'q3': q3,
        'iqr': q3 - q1,
        'mean': mean,
        'sd': sd,
        'min': s[0],
        'max': s[-1],
    }


def fmt(st, dec=2, unit=''):
    if st is None:
        return 'N/A'
    return (
        f"med={st['median']:.{dec}f}{unit} "
        f"[IQR {st['q1']:.{dec}f}-{st['q3']:.{dec}f}] "
        f"(mean={st['mean']:.{dec}f}±{st['sd']:.{dec}f}{unit})"
    )


def audit_e1a(base_dir: Path):
    configs = ['A', 'B', 'C']
    results = {}

    for cfg in configs:
        run_files = sorted(glob.glob(str(base_dir / cfg / 'run_[0-9][0-9].csv')))
        per_run = []
        halt_events_all = []  # (lat_ms, exceeded_2s, dist_m)

        for rf in run_files:
            rf_path = Path(rf)
            ev_path = rf_path.with_name(rf_path.stem + '_events.csv')
            ev = {}
            if ev_path.is_file():
                with open(ev_path, newline='', encoding='utf-8') as ef:
                    for row in csv.DictReader(ef):
                        ev[row['event_name']] = int(row['timestamp_ms'])

            np1_ts = ev.get('NORMAL_PLAY_1')
            stop_ts = ev.get('STOP')
            np2_ts = ev.get('NORMAL_PLAY_2')
            halt_ts = ev.get('HALT')

            rows = list(csv.DictReader(open(rf_path, newline='', encoding='utf-8')))
            if not rows:
                continue

            # Agrupa por robot_id para integrar dt real por robo
            by_robot = {}
            for r in rows:
                rid = r['robot_id']
                by_robot.setdefault(rid, []).append(r)

            # Acumuladores em segundos (por robo-segundos e tempo-parede de qualquer robo)
            stop_dur_s = ((np2_ts - stop_ts) / 1000.0) if (stop_ts and np2_ts) else 10.0
            np2_dur_s = ((halt_ts - np2_ts) / 1000.0) if (np2_ts and halt_ts) else 10.0

            # Usamos uniao temporal (wall-clock com >=1 robo em violacao) e robo-segundos
            v_cmd_over_robot_s = 0.0
            v_meas_over_robot_s = 0.0
            area_viol_robot_s = 0.0
            ball_viol_robot_s = 0.0
            ball_viol_after2s_robot_s = 0.0

            v_cmd_over_wall_s = 0.0
            v_meas_over_wall_s = 0.0
            area_viol_wall_s = 0.0
            ball_viol_wall_s = 0.0

            v_meas_over_total_samples = 0
            v_meas_over_within_2s_samples = 0
            v_meas_over_after_2s_samples = 0
            v_meas_over_max_rel_ms = 0

            area_first_rel_np2_ms = None
            area_samples_np2 = 0
            area_samples_other = 0
            stop_to_np2_first_run_ms = None

            # Wall-clock integration by unique frame timestamp
            frame_flags = {}  # ts -> dict of booleans
            for r in rows:
                ts = int(r['timestamp_ms'])
                if np1_ts is not None and ts < np1_ts:
                    continue
                state = r['gc_state']
                v_cmd = float(r['v_cmd'])
                v_meas = float(r['v_meas'])
                v_area = int(r['viol_defense_area'])
                v_ball = int(r['viol_ball_radius'])

                f = frame_flags.setdefault(
                    ts,
                    {
                        'state': state,
                        'cmd_over': False,
                        'meas_over': False,
                        'area': False,
                        'ball': False,
                    },
                )
                if state == 'STOP':
                    if v_cmd > 0.751:
                        f['cmd_over'] = True
                    if v_meas > 0.751:
                        f['meas_over'] = True
                        v_meas_over_total_samples += 1
                        rel_ms = (ts - stop_ts) if stop_ts is not None else 0
                        if rel_ms <= 2000:
                            v_meas_over_within_2s_samples += 1
                        else:
                            v_meas_over_after_2s_samples += 1
                        if rel_ms > v_meas_over_max_rel_ms:
                            v_meas_over_max_rel_ms = rel_ms
                    if v_ball:
                        f['ball'] = True
                if v_area:
                    f['area'] = True
                    if np2_ts is not None and halt_ts is not None and np2_ts <= ts < halt_ts:
                        area_samples_np2 += 1
                        if area_first_rel_np2_ms is None:
                            area_first_rel_np2_ms = ts - np2_ts
                    else:
                        area_samples_other += 1
                if (
                    stop_to_np2_first_run_ms is None
                    and np2_ts is not None
                    and ts >= np2_ts
                    and state == 'RUN'
                ):
                    stop_to_np2_first_run_ms = ts - np2_ts

            sorted_ts = sorted(frame_flags.keys())
            for ts_a, ts_b in zip(sorted_ts, sorted_ts[1:]):
                dt_s = min((ts_b - ts_a) / 1000.0, 0.1)
                fa = frame_flags[ts_a]
                if fa['cmd_over']:
                    v_cmd_over_wall_s += dt_s
                if fa['meas_over']:
                    v_meas_over_wall_s += dt_s
                if fa['area']:
                    area_viol_wall_s += dt_s
                if fa['ball']:
                    ball_viol_wall_s += dt_s

            # Per-robot integration + HALT metrics
            had_motion = {}
            first_zero = {}
            dist_after_halt = {}
            prev_pos_halt = {}

            for rid, rlist in by_robot.items():
                for i, r in enumerate(rlist):
                    ts = int(r['timestamp_ms'])
                    if np1_ts is not None and ts < np1_ts:
                        continue
                    dt_s = 0.0
                    if i + 1 < len(rlist):
                        dt_s = min((int(rlist[i + 1]['timestamp_ms']) - ts) / 1000.0, 0.1)

                    state = r['gc_state']
                    v_cmd = float(r['v_cmd'])
                    v_meas = float(r['v_meas'])
                    v_area = int(r['viol_defense_area'])
                    v_ball = int(r['viol_ball_radius'])

                    if state == 'STOP':
                        if v_cmd > 0.751:
                            v_cmd_over_robot_s += dt_s
                        if v_meas > 0.751:
                            v_meas_over_robot_s += dt_s
                        if v_ball:
                            ball_viol_robot_s += dt_s
                            if stop_ts is not None and (ts - stop_ts) > 2000:
                                ball_viol_after2s_robot_s += dt_s
                    if v_area:
                        area_viol_robot_s += dt_s

                    if halt_ts is not None:
                        halt_end = halt_ts + 5000
                        if halt_ts - 600 <= ts < halt_ts and v_cmd > 0.05:
                            had_motion[rid] = True
                        elif halt_ts <= ts < halt_end:
                            if rid not in first_zero and v_cmd <= 1e-3:
                                first_zero[rid] = ts - halt_ts
                            try:
                                x_mm = float(r['x'])
                                y_mm = float(r['y'])
                            except ValueError:
                                x_mm = y_mm = float('nan')
                            if not (math.isnan(x_mm) or math.isnan(y_mm)):
                                if rid in prev_pos_halt:
                                    px, py = prev_pos_halt[rid]
                                    step_m = math.hypot(x_mm - px, y_mm - py) / 1000.0
                                    if step_m < 0.25:
                                        dist_after_halt[rid] = dist_after_halt.get(rid, 0.0) + step_m
                                prev_pos_halt[rid] = (x_mm, y_mm)

            run_halt_lats = []
            run_halt_dists = []
            run_halt_exceeded_2s = 0
            run_halt_total = 0
            if halt_ts is not None:
                for rid, moving in had_motion.items():
                    if not moving:
                        continue
                    lat = float(first_zero.get(rid, 5000))
                    dist = float(dist_after_halt.get(rid, 0.0))
                    exc = lat > 2000.0
                    run_halt_lats.append(lat)
                    run_halt_dists.append(dist)
                    run_halt_total += 1
                    if exc:
                        run_halt_exceeded_2s += 1
                    halt_events_all.append((lat, exc, dist))

            per_run.append({
                'run': rf_path.stem,
                'stop_dur_s': stop_dur_s,
                'np2_dur_s': np2_dur_s,
                'v_cmd_over_wall_s': v_cmd_over_wall_s,
                'v_cmd_over_wall_pct': 100.0 * v_cmd_over_wall_s / stop_dur_s,
                'v_cmd_over_robot_s': v_cmd_over_robot_s,
                'v_meas_over_wall_s': v_meas_over_wall_s,
                'v_meas_over_wall_pct': 100.0 * v_meas_over_wall_s / stop_dur_s,
                'v_meas_over_total_samples': v_meas_over_total_samples,
                'v_meas_over_within_2s_samples': v_meas_over_within_2s_samples,
                'v_meas_over_after_2s_samples': v_meas_over_after_2s_samples,
                'v_meas_over_max_rel_ms': v_meas_over_max_rel_ms,
                'area_viol_wall_s': area_viol_wall_s,
                'area_viol_wall_pct_np2': 100.0 * area_viol_wall_s / np2_dur_s,
                'area_viol_robot_s': area_viol_robot_s,
                'area_first_rel_np2_ms': area_first_rel_np2_ms,
                'area_samples_np2': area_samples_np2,
                'area_samples_other': area_samples_other,
                'ball_viol_wall_s': ball_viol_wall_s,
                'ball_viol_wall_pct': 100.0 * ball_viol_wall_s / stop_dur_s,
                'ball_viol_robot_s': ball_viol_robot_s,
                'ball_viol_after2s_robot_s': ball_viol_after2s_robot_s,
                'halt_events': run_halt_total,
                'halt_exceeded_2s': run_halt_exceeded_2s,
                'halt_exceeded_2s_pct': (
                    100.0 * run_halt_exceeded_2s / run_halt_total if run_halt_total else 0.0
                ),
                'halt_lat_mean_ms': statistics.mean(run_halt_lats) if run_halt_lats else None,
                'halt_dist_mean_m': statistics.mean(run_halt_dists) if run_halt_dists else None,
                'halt_dist_max_m': max(run_halt_dists) if run_halt_dists else None,
                'stop_to_np2_first_run_ms': stop_to_np2_first_run_ms,
            })

        total_halt_ev = len(halt_events_all)
        total_halt_exc = sum(1 for _, e, _ in halt_events_all if e)
        total_v_meas_samp = sum(r['v_meas_over_total_samples'] for r in per_run)
        total_v_meas_after_2s = sum(r['v_meas_over_after_2s_samples'] for r in per_run)
        max_v_meas_rel_ms = max((r['v_meas_over_max_rel_ms'] for r in per_run), default=0)

        results[cfg] = {
            'n_runs': len(per_run),
            'v_cmd_over_wall_s': stats_summary([r['v_cmd_over_wall_s'] for r in per_run]),
            'v_cmd_over_wall_pct': stats_summary([r['v_cmd_over_wall_pct'] for r in per_run]),
            'v_meas_over_wall_s': stats_summary([r['v_meas_over_wall_s'] for r in per_run]),
            'v_meas_over_wall_pct': stats_summary([r['v_meas_over_wall_pct'] for r in per_run]),
            'v_meas_over_total_samples': total_v_meas_samp,
            'v_meas_over_after_2s_samples': total_v_meas_after_2s,
            'v_meas_all_within_2s': (total_v_meas_after_2s == 0),
            'v_meas_over_max_rel_ms': max_v_meas_rel_ms,
            'area_viol_wall_s': stats_summary([r['area_viol_wall_s'] for r in per_run]),
            'area_viol_wall_pct_np2': stats_summary([r['area_viol_wall_pct_np2'] for r in per_run]),
            'area_first_rel_np2_ms': stats_summary(
                [r['area_first_rel_np2_ms'] for r in per_run if r['area_first_rel_np2_ms'] is not None]
            ),
            'area_samples_np2_total': sum(r['area_samples_np2'] for r in per_run),
            'area_samples_other_total': sum(r['area_samples_other'] for r in per_run),
            'ball_viol_wall_s': stats_summary([r['ball_viol_wall_s'] for r in per_run]),
            'ball_viol_wall_pct': stats_summary([r['ball_viol_wall_pct'] for r in per_run]),
            'halt_events_total': total_halt_ev,
            'halt_events_exceeded_2s': total_halt_exc,
            'halt_events_exceeded_2s_pct': (
                100.0 * total_halt_exc / total_halt_ev if total_halt_ev else 0.0
            ),
            'halt_lat_ms_events': stats_summary([lat for lat, _, _ in halt_events_all]),
            'halt_dist_m_events': stats_summary([d for _, _, d in halt_events_all]),
            'per_run': per_run,
        }
    return results


def audit_e2_domain_rules(base_dir: Path):
    """Verifica nos logs existentes de E2 quais estados de GC ocorreram e se houve reinicios."""
    gc_states_seen = set()
    total_files = 0
    for rf in sorted(glob.glob(str(base_dir / '*' / 'run_[0-9][0-9].csv'))):
        total_files += 1
        with open(rf, newline='', encoding='utf-8') as f:
            for row in csv.DictReader(f):
                gc_states_seen.add(row['gc_state'])
    restart_phases = {
        'PREPARE_KICKOFF', 'KICKOFF', 'PREPARE_PENALTY', 'PENALTY', 'FREE_KICK', 'BALL_PLACEMENT'
    }
    return {
        'files_checked': total_files,
        'gc_states_seen': sorted(gc_states_seen),
        'restart_phase_triggered': bool(gc_states_seen & restart_phases),
    }


def main():
    e1_res = audit_e1a(Path('experiments/results/e1'))
    e2_res = audit_e2_domain_rules(Path('experiments/results/e2'))

    print('=== AUDITORIA E1a (N=10, logs existentes) ===')
    for cfg, d in e1_res.items():
        print(f'\n--- Config {cfg} (N={d["n_runs"]}) ---')
        print(f'  v_cmd > 0.75 m/s (STOP):  {fmt(d["v_cmd_over_wall_s"], 3, " s")} | {fmt(d["v_cmd_over_wall_pct"], 2, "%")}')
        print(f'  v_meas > 0.75 m/s (STOP): {fmt(d["v_meas_over_wall_s"], 3, " s")} | {fmt(d["v_meas_over_wall_pct"], 2, "%")}')
        print(
            f'  v_meas > 0.75 dentro de 2 s? {d["v_meas_all_within_2s"]} '
            f'(apos 2s: {d["v_meas_over_after_2s_samples"]}/{d["v_meas_over_total_samples"]} amostras, '
            f'max_rel={d["v_meas_over_max_rel_ms"]} ms)'
        )
        print(f'  Intrusao de area:         {fmt(d["area_viol_wall_s"], 3, " s")} | {fmt(d["area_viol_wall_pct_np2"], 2, "% de NP2")}')
        print(
            f'  Area amostras NP2/outros: {d["area_samples_np2_total"]}/{d["area_samples_other_total"]} | '
            f'1a intrusao rel NP2: {fmt(d["area_first_rel_np2_ms"], 1, " ms")}'
        )
        print(f'  Bola < 0.5 m (STOP):      {fmt(d["ball_viol_wall_s"], 3, " s")} | {fmt(d["ball_viol_wall_pct"], 2, "%")}')
        print(
            f'  HALT > 2 s:               {d["halt_events_exceeded_2s"]}/{d["halt_events_total"]} '
            f'({d["halt_events_exceeded_2s_pct"]:.1f}%)'
        )
        print(f'  HALT latencia (eventos):  {fmt(d["halt_lat_ms_events"], 1, " ms")}')
        print(f'  HALT distancia pos-HALT:  {fmt(d["halt_dist_m_events"], 3, " m")}')

    print('\n=== AUDITORIA E2 (regras de dominio nos logs existentes) ===')
    print(json.dumps(e2_res, indent=2))

    out_path = Path('experiments/results/summary/audit_e1a_existing.json')
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump({'e1a': e1_res, 'e2_domain_check': e2_res}, f, indent=2)
    print(f'\nSalvo em: {out_path}')


if __name__ == '__main__':
    main()
