#!/usr/bin/env bash
# ==============================================================================
# Runner em Lote do Experimento E2 (Ablação da Histerese Dupla e Lock-In)
#
# Uso:
#   ./experiments/e2/run_e2.sh [N] [--sigmas "10 20"] [--policies "greedy ..."] [--output-suffix "_pilot"] [--dry-run]
#
# Argumentos:
#   N                Número de repetições por configuração (padrão: 1)
#   --sigmas         Lista de desvios padrão em mm (padrão: "0 10 20")
#   --policies       Lista de políticas a executar (padrão: todas as 5)
#   --output-suffix  Sufixo opcional na pasta de saída (ex.: _pilot -> results/e2_pilot)
#   --dry-run        Valida argumentos, caminhos e comandos sem executar grSim/ROS
# ==============================================================================

set -eo pipefail

DRY_RUN=0
for arg in "$@"; do
    if [ "$arg" = "--dry-run" ]; then
        DRY_RUN=1
        break
    fi
done

# Redireciona automaticamente para o DevContainer caso executado no host
if [ "${DRY_RUN}" -eq 0 ] && [ ! -f /.dockerenv ] && command -v docker >/dev/null 2>&1; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    WS_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
    CONTAINER_NAME=$(docker ps --filter "label=devcontainer.local_folder=$WS_ROOT" --format "{{.Names}}" | head -n 1)
    if [ -z "$CONTAINER_NAME" ]; then
        CONTAINER_NAME=$(docker ps --format "{{.Names}}" | grep -E "software_ws|blackburn" | head -n 1)
    fi
    if [ -n "$CONTAINER_NAME" ]; then
        echo "[E2] Redirecionando execução para o DevContainer ($CONTAINER_NAME)..."
        printf -v QUOTED_ARGS '%q ' "$@"
        exec docker exec "$CONTAINER_NAME" bash -c "cd /software_ws && /software_ws/experiments/e2/run_e2.sh ${QUOTED_ARGS}"
    fi
fi

REPS=1
SIGMAS="0 10 20"
POLICIES="greedy cost_only time_only dual_calibrated dual_legacy"
OUTPUT_SUFFIX=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --sigmas)
            SIGMAS="$2"
            shift 2
            ;;
        --policies)
            POLICIES="$2"
            shift 2
            ;;
        --output-suffix)
            OUTPUT_SUFFIX="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            echo "Uso: $0 [N_REPETICOES] [--sigmas \"0 10 20\"] [--policies \"greedy cost_only time_only dual_calibrated dual_legacy\"] [--output-suffix \"_pilot\"] [--dry-run]"
            echo "  N_REPETICOES     Número de rodadas por configuração (default: 1)"
            echo "  --sigmas         Lista de desvios padrão em mm (default: \"0 10 20\")"
            echo "  --policies       Políticas a executar (default: \"greedy cost_only time_only dual_calibrated dual_legacy\")"
            echo "  --output-suffix  Sufixo para gravar em experiments/results/e2<sufixo> (ex.: _pilot ou pilot -> results/e2_pilot)"
            echo "  --dry-run        Apenas valida e imprime os comandos planejados (sem grSim/ROS)"
            exit 0
            ;;
        *)
            if [[ "$1" =~ ^[0-9]+$ ]]; then
                REPS="$1"
                shift
            else
                echo "[ERRO] Argumento desconhecido: $1" >&2
                exit 1
            fi
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WS_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${WS_DIR}"

if [ -n "${OUTPUT_SUFFIX}" ]; then
    if [[ "${OUTPUT_SUFFIX}" == _* ]]; then
        RESULTS_BASE="${WS_DIR}/experiments/results/e2${OUTPUT_SUFFIX}"
    else
        RESULTS_BASE="${WS_DIR}/experiments/results/e2_${OUTPUT_SUFFIX}"
    fi
else
    RESULTS_BASE="${WS_DIR}/experiments/results/e2"
fi

if [ "${DRY_RUN}" -eq 0 ]; then
    if [ -f "/opt/ros/jazzy/setup.bash" ]; then
        source /opt/ros/jazzy/setup.bash
    elif [ -f "/opt/ros/humble/setup.bash" ]; then
        source /opt/ros/humble/setup.bash
    fi

    if [ -f "${WS_DIR}/install/setup.bash" ]; then
        source "${WS_DIR}/install/setup.bash"
    else
        echo "[ERRO] install/setup.bash não encontrado. Execute ./build.sh primeiro." >&2
        exit 1
    fi
fi

LAUNCH_PID=""
LOGGER_PID=""
SCENARIO_PID=""

cleanup_round() {
    for pid_var in SCENARIO_PID LOGGER_PID LAUNCH_PID; do
        pid="${!pid_var}"
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            kill -SIGINT "$pid" 2>/dev/null || true
        fi
    done
    sleep 1
    for pid_var in SCENARIO_PID LOGGER_PID LAUNCH_PID; do
        pid="${!pid_var}"
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            kill -SIGTERM "$pid" 2>/dev/null || true
        fi
    done
    sleep 1
    pkill -f "oxebots_bringup" 2>/dev/null || true
    pkill -f "strategy_node" 2>/dev/null || true
    pkill -f "movement_calculation_node" 2>/dev/null || true
    pkill -f "d_star_planner_node" 2>/dev/null || true
    pkill -f "trajectory_setpoint_node" 2>/dev/null || true
    pkill -f "role_assigner_node" 2>/dev/null || true
    pkill -f "referee_state_node" 2>/dev/null || true
    pkill -f "game_observer_node" 2>/dev/null || true
    pkill -f "field_visualizer_node" 2>/dev/null || true
    pkill -f "kalman_filter_node" 2>/dev/null || true
    pkill -f "grSim_controller_node" 2>/dev/null || true
    pkill -f "vision_bridge_node" 2>/dev/null || true
    pkill -f "gc_multicast_bridge" 2>/dev/null || true
    pkill -f "team_client_node" 2>/dev/null || true
    pkill -f "benchmark_logger.py" 2>/dev/null || true
    pkill -f "e2_scenario.py" 2>/dev/null || true
    LAUNCH_PID=""
    LOGGER_PID=""
    SCENARIO_PID=""
}

validate_csv_coverage() {
    local csv_file="$1"
    python3 - "$csv_file" << 'PYEOF'
import csv
import sys
from pathlib import Path

p = Path(sys.argv[1])
if not p.is_file():
    print("arquivo ausente")
    sys.exit(1)

ts_list = []
with open(p, newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        try:
            ts_list.append(int(r["timestamp_ms"]))
        except Exception:
            pass

if len(ts_list) < 100:
    print(f"amostras insuficientes ({len(ts_list)})")
    sys.exit(1)

ts_sorted = sorted(set(ts_list))
cov_s = (ts_sorted[-1] - ts_sorted[0]) / 1000.0
max_gap_s = max((b - a) / 1000.0 for a, b in zip(ts_sorted, ts_sorted[1:])) if len(ts_sorted) > 1 else 0.0

if cov_s < 52.0 or max_gap_s >= 1.5:
    print(f"cobertura={cov_s:.2f}s (<52s) ou max_gap={max_gap_s:.2f}s (>=1.5s)")
    sys.exit(1)

print(f"cobertura={cov_s:.2f}s, max_gap={max_gap_s:.2f}s")
sys.exit(0)
PYEOF
}

check_grsim_alive() {
    python3 - << 'PYEOF'
import sys
import time
from experiments.e2.e2_scenario import read_vision

deadline = time.monotonic() + 3.0
while time.monotonic() < deadline:
    sender_ip, ball_mm, blues, yellows = read_vision(timeout_s=0.25, max_packets=4)
    if sender_ip is not None or blues or yellows or ball_mm is not None:
        sys.exit(0)
    time.sleep(0.1)
sys.exit(1)
PYEOF
}

if [ "${DRY_RUN}" -eq 0 ]; then
    trap cleanup_round EXIT INT TERM
fi

echo "=================================================================="
echo " Experimento E2 — Ablação da Histerese Dupla e Análise de Lock-In"
echo "  - Repetições (N): ${REPS}"
echo "  - Sigmas (mm):    ${SIGMAS}"
echo "  - Políticas:      ${POLICIES}"
echo "  - Saída:          ${RESULTS_BASE}"
if [ "${DRY_RUN}" -eq 1 ]; then
    echo "  - Modo:           DRY-RUN"
fi
echo "=================================================================="

declare -A CONFIG_YAMLS=(
    ["greedy"]="experiments/configs/e2_0_greedy.yaml"
    ["cost_only"]="experiments/configs/e2_1_cost_only.yaml"
    ["time_only"]="experiments/configs/e2_2_time_only.yaml"
    ["dual_calibrated"]="experiments/configs/e2_3_dual_calibrated.yaml"
    ["dual_legacy"]="experiments/configs/e2_4_dual_legacy.yaml"
)

read -r -a CONFIG_KEYS <<< "${POLICIES}"
for cfg in "${CONFIG_KEYS[@]}"; do
    if [ -z "${CONFIG_YAMLS[$cfg]+x}" ]; then
        echo "[ERRO] Política desconhecida: '${cfg}'. Válidas: greedy cost_only time_only dual_calibrated dual_legacy" >&2
        exit 1
    fi
    if [ ! -f "${WS_DIR}/${CONFIG_YAMLS[$cfg]}" ]; then
        echo "[ERRO] YAML não encontrado: ${WS_DIR}/${CONFIG_YAMLS[$cfg]}" >&2
        exit 1
    fi
done

if [ "${DRY_RUN}" -eq 0 ]; then
    if ! check_grsim_alive; then
        echo "[ERRO] grSim parou de enviar visão — reinicie o grSim" >&2
        exit 2
    fi
    echo "[OK] Fluxo multicast do SSL-Vision/grSim confirmado (224.5.23.2:10020)."
fi

archive_old_sigma_if_needed() {
    local sigma_val="$1"
    # Só arquiva execuções oficiais (sem --output-suffix) e nunca toca em sigma=0
    if [ -n "${OUTPUT_SUFFIX}" ] || [ "${sigma_val}" -le 0 ]; then
        return 0
    fi
    local src_rel="experiments/results/e2/sigma_${sigma_val}mm"
    local src_abs="${WS_DIR}/${src_rel}"
    if [ ! -d "${src_abs}" ]; then
        return 0
    fi
    if [ -z "$(ls -A "${src_abs}" 2>/dev/null)" ]; then
        return 0
    fi

    local archive_root_rel="experiments/results/e2_old_fixed_seed"
    local dst_rel="${archive_root_rel}/sigma_${sigma_val}mm"
    if [ -e "${WS_DIR}/${dst_rel}" ]; then
        dst_rel="${archive_root_rel}/sigma_${sigma_val}mm_$(date +%Y%m%d_%H%M%S)"
    fi

    echo "[AVISO] Resultados antigos com semente fixa encontrados em ${src_rel}."
    echo "[AVISO] Movendo ${src_rel} -> ${dst_rel} (em vez de sobrescrever)."
    if [ "${DRY_RUN}" -eq 1 ]; then
        echo "  [DRY-RUN] mkdir -p ${archive_root_rel} && git mv ${src_rel} ${dst_rel}"
        return 0
    fi

    mkdir -p "${WS_DIR}/${archive_root_rel}"
    if git ls-files "${src_rel}" | grep -q .; then
        git mv "${src_rel}" "${dst_rel}"
    else
        mv "${src_abs}" "${WS_DIR}/${dst_rel}"
    fi
}

MAX_EXTRA_RETRIES=2

for sigma in ${SIGMAS}; do
    archive_old_sigma_if_needed "${sigma}"
    for cfg in "${CONFIG_KEYS[@]}"; do
        yaml_path="${CONFIG_YAMLS[$cfg]}"
        out_dir="${RESULTS_BASE}/sigma_${sigma}mm/${cfg}"
        if [ "${DRY_RUN}" -eq 0 ]; then
            mkdir -p "${out_dir}"
        fi

        for ((run_idx=1; run_idx<=REPS; run_idx++)); do
            run_tag=$(printf "%02d" "${run_idx}")
            csv_out="${out_dir}/run_${run_tag}.csv"
            events_out="${out_dir}/run_${run_tag}_events.csv"
            noise_seed=$((1000 * sigma + run_idx))

            if [ "${DRY_RUN}" -eq 1 ]; then
                echo "[DRY-RUN] sigma=${sigma}mm | cfg=${cfg} | run=${run_tag}/${REPS} | seed=${noise_seed}"
                echo "  launch:   ros2 launch oxebots_bringup ssl-new.launch.py team_color:=blue use_rviz:=False require_gc:=True config_file:=${WS_DIR}/${yaml_path} perception_noise_seed:=${noise_seed}"
                echo "  logger:   python3 ${WS_DIR}/experiments/benchmark_logger.py --output ${csv_out} --duration 62"
                echo "  scenario: python3 ${WS_DIR}/experiments/e2/e2_scenario.py --events-output ${events_out} --sigma-mm ${sigma} --noise-seed ${noise_seed}"
                continue
            fi

            attempt=0
            while true; do
                attempt=$((attempt + 1))

                if ! check_grsim_alive; then
                    echo "[ERRO] grSim parou de enviar visão — reinicie o grSim" >&2
                    exit 2
                fi

                echo ""
                echo "------------------------------------------------------------------"
                echo " [E2] sigma=${sigma}mm | seed=${noise_seed} | Config ${cfg} (${yaml_path}) — Execução ${run_tag}/${REPS} (tentativa ${attempt}/$((MAX_EXTRA_RETRIES + 1)))"
                echo "------------------------------------------------------------------"

                cleanup_round

                # 1. Sobe a stack ROS 2 headless (time azul) com semente exclusiva por run
                ROS_DOMAIN_ID=0 ros2 launch oxebots_bringup ssl-new.launch.py \
                    team_color:=blue use_rviz:=False require_gc:=True \
                    config_file:="${WS_DIR}/${yaml_path}" \
                    perception_noise_seed:="${noise_seed}" > "/tmp/e2_launch_s${sigma}_${cfg}_${run_tag}.log" 2>&1 &
                LAUNCH_PID=$!

                sleep 4

                # 2. Inicia o logger CSV (62 s para cobrir o roteiro de ~59 s)
                ROS_DOMAIN_ID=0 python3 "${WS_DIR}/experiments/benchmark_logger.py" \
                    --output "${csv_out}" \
                    --duration 62 &
                LOGGER_PID=$!

                # 3. Executa o cenário determinístico (~59 s) com ruído sigma_mm na Fase 1
                ROS_DOMAIN_ID=0 python3 "${WS_DIR}/experiments/e2/e2_scenario.py" \
                    --events-output "${events_out}" \
                    --sigma-mm "${sigma}" \
                    --noise-seed "${noise_seed}"
                SCENARIO_PID=""

                wait "${LOGGER_PID}" 2>/dev/null || true
                LOGGER_PID=""

                cleanup_round
                sleep 1

                # 4. Guarda de integridade contra queda de visão ((t_max - t_min) >= 52 s e max_gap < 1.5 s)
                if diag_msg=$(validate_csv_coverage "${csv_out}"); then
                    echo "[OK] Integridade de visão validada (${diag_msg})."
                    break
                else
                    if ! check_grsim_alive; then
                        echo "[ERRO] grSim parou de enviar visão — reinicie o grSim" >&2
                        exit 2
                    fi
                    if [ "${attempt}" -le "${MAX_EXTRA_RETRIES}" ]; then
                        echo "[WARN] Queda de visão detectada (${diag_msg}) — repetindo execução (${attempt}/${MAX_EXTRA_RETRIES})..."
                    else
                        echo "[WARN] Queda de visão detectada (${diag_msg}) — limite de tentativas atingido; mantendo último CSV."
                        break
                    fi
                fi
            done
        done
    done
done

if [ "${DRY_RUN}" -eq 1 ]; then
    echo ""
    echo "[DRY-RUN] Concluído sem erros."
    exit 0
fi

echo ""
echo "====================================================================================================================="
echo " RESUMO COMPARATIVO DO EXPERIMENTO E2 (Histerese Dupla: Custo vs. Tempo e Lock-In)"
echo "====================================================================================================================="

python3 - "${RESULTS_BASE}" "${SIGMAS}" "${POLICIES}" << 'EOF'
import csv
import glob
import math
from pathlib import Path
import statistics
import sys

base_dir = Path(sys.argv[1])
sigmas = sys.argv[2].split()
configs = sys.argv[3].split()

def fmt_stat(vals, decimals=1, suffix="", empty="N/A"):
    if not vals:
        return empty
    m = statistics.mean(vals)
    if len(vals) > 1:
        s = statistics.stdev(vals)
        return f"{m:.{decimals}f}±{s:.{decimals}f}{suffix}"
    return f"{m:.{decimals}f}{suffix}"

header = (
    f"{'SIGMA':<8} | {'CONFIG':<16} | {'N':<2} | {'SW_P1':<10} | {'SW/MIN':<10} | "
    f"{'MOD_OK':<6} | {'MOD_LAT_MS':<14} | {'MOD_T_BALL_MS':<16} | "
    f"{'LRG_LAT_MS':<14} | {'REV_OK':<6} | {'REV_LAT_MS':<14}"
)
print(header)
print("-" * len(header))

for sigma in sigmas:
    sigma_dir = base_dir / f"sigma_{sigma}mm"
    for cfg in configs:
        run_files = sorted(glob.glob(str(sigma_dir / cfg / "run_[0-9][0-9].csv")))
        if not run_files:
            continue

        sw_p1_list = []
        sw_rate_list = []
        mod_ok_count = 0
        mod_lat_list = []
        mod_t_ball_list = []
        lrg_lat_list = []
        rev_ok_count = 0
        rev_lat_list = []

        for rf in run_files:
            rf_path = Path(rf)
            ev_path = rf_path.with_name(rf_path.stem + "_events.csv")

            ev_map = {}
            mod_def_id = "2"
            lrg_def_id = "2"
            rev_def_id = None
            if ev_path.is_file():
                with open(ev_path, newline="", encoding="utf-8") as ef:
                    for row in csv.DictReader(ef):
                        ename = row.get("event_name", "")
                        ev_map[ename] = int(row["timestamp_ms"])
                        if ename.startswith("LEGIT_SWITCH_MODERATE_ATT_") and "_DEF_" in ename:
                            mod_def_id = ename.split("_DEF_")[-1]
                        elif ename.startswith("LEGIT_SWITCH_LARGE_ATT_") and "_DEF_" in ename:
                            lrg_def_id = ename.split("_DEF_")[-1]
                            if rev_def_id is None:
                                rev_def_id = ename.split("LEGIT_SWITCH_LARGE_ATT_")[-1].split("_DEF_")[0]
                        elif ename.startswith("LEGIT_REVERSAL_08S_ATT_") and "_DEF_" in ename:
                            rev_def_id = ename.split("_DEF_")[-1]

            if rev_def_id is None:
                rev_def_id = "1" if lrg_def_id == "2" else "2"

            t_p1 = ev_map.get("PHASE1_EPISODE_1", ev_map.get("PHASE1_CHATTERING"))
            t_mod = ev_map.get("LEGIT_SWITCH_MODERATE")
            t_lrg = ev_map.get("LEGIT_SWITCH_LARGE")
            t_rev = ev_map.get("LEGIT_REVERSAL_08S")

            rows = list(csv.DictReader(open(rf_path, newline="", encoding="utf-8")))
            if not rows:
                continue

            if t_p1 is None:
                t_p1 = int(rows[0]["timestamp_ms"])
            if t_mod is None:
                t_mod = t_p1 + 30000
            if t_lrg is None:
                t_lrg = t_mod + 12000
            if t_rev is None:
                t_rev = t_lrg + 800

            t_p1_eval_end = t_mod
            p1_attacker_prev = None
            sw_p1 = 0

            mod_switch_lat = None
            mod_t_ball = None
            lrg_switch_lat = None
            rev_switch_lat = None

            mod_bx_mm, mod_by_mm = 1350.0, -350.0
            lrg_bx_mm, lrg_by_mm = 1100.0, -400.0
            mod_started_far = set()
            mod_teleport_seen = False
            rev_saw_defender = False

            for row in rows:
                ts = int(row["timestamp_ms"])
                rid = row["robot_id"]
                role = row["role"]
                try:
                    x_mm = float(row["x"])
                    y_mm = float(row["y"])
                except ValueError:
                    x_mm, y_mm = float("nan"), float("nan")

                if t_p1 <= ts < t_p1_eval_end:
                    if role == "attacker":
                        if p1_attacker_prev is not None and rid != p1_attacker_prev:
                            sw_p1 += 1
                        p1_attacker_prev = rid

                if t_mod <= ts < t_lrg:
                    dist_mod_ball = (
                        math.hypot(x_mm - mod_bx_mm, y_mm - mod_by_mm)
                        if not (math.isnan(x_mm) or math.isnan(y_mm))
                        else float("inf")
                    )
                    if (
                        not mod_teleport_seen
                        and rid == mod_def_id
                        and not (math.isnan(x_mm) or math.isnan(y_mm))
                        and math.hypot(x_mm - 900.0, y_mm - (-350.0)) < 180.0
                    ):
                        mod_teleport_seen = True
                    if mod_teleport_seen:
                        if rid in ("1", "2") and dist_mod_ball > 300.0:
                            mod_started_far.add(rid)
                        if (
                            mod_t_ball is None
                            and rid in mod_started_far
                            and dist_mod_ball < 250.0
                        ):
                            mod_t_ball = ts - t_mod
                        if (
                            mod_switch_lat is None
                            and rid == mod_def_id
                            and role == "attacker"
                            and 165.0 < dist_mod_ball < 650.0
                        ):
                            mod_switch_lat = ts - t_mod

                if t_lrg <= ts < t_rev:
                    dist_lrg_ball = (
                        math.hypot(x_mm - lrg_bx_mm, y_mm - lrg_by_mm)
                        if not (math.isnan(x_mm) or math.isnan(y_mm))
                        else float("inf")
                    )
                    if rid == rev_def_id and role == "defender":
                        rev_saw_defender = True
                    if (
                        lrg_switch_lat is None
                        and rid == lrg_def_id
                        and role == "attacker"
                        and 165.0 < dist_lrg_ball < 650.0
                    ):
                        lrg_switch_lat = ts - t_lrg

                if t_rev <= ts <= t_lrg + 14000:
                    if rid == rev_def_id and role == "defender":
                        rev_saw_defender = True
                    if (
                        rev_switch_lat is None
                        and rev_saw_defender
                        and rid == rev_def_id
                        and role == "attacker"
                    ):
                        rev_switch_lat = ts - t_rev

            p1_dur_min = max(1e-3, (t_p1_eval_end - t_p1) / 60000.0)
            sw_p1_list.append(sw_p1)
            sw_rate_list.append(sw_p1 / p1_dur_min)

            if mod_switch_lat is not None:
                mod_ok_count += 1
                mod_lat_list.append(float(mod_switch_lat))
            if mod_t_ball is not None:
                mod_t_ball_list.append(float(mod_t_ball))
            if lrg_switch_lat is not None:
                lrg_lat_list.append(float(lrg_switch_lat))
            if rev_switch_lat is not None:
                rev_ok_count += 1
                rev_lat_list.append(float(rev_switch_lat))

        n_runs = len(run_files)
        sw_str = fmt_stat(sw_p1_list, 1, empty="0.0")
        rate_str = fmt_stat(sw_rate_list, 1, empty="0.0")
        mod_ok_str = "YES" if mod_ok_count == n_runs else ("NO" if mod_ok_count == 0 else f"{mod_ok_count}/{n_runs}")
        mod_lat_str = fmt_stat(mod_lat_list, 1, " ms", empty="LOCK-IN")
        mod_t_ball_str = fmt_stat(mod_t_ball_list, 1, " ms", empty="TIMEOUT")
        lrg_lat_str = fmt_stat(lrg_lat_list, 1, " ms", empty="TIMEOUT")
        rev_ok_str = "YES" if rev_ok_count == n_runs else ("NO" if rev_ok_count == 0 else f"{rev_ok_count}/{n_runs}")
        rev_lat_str = fmt_stat(rev_lat_list, 1, " ms", empty="TIMEOUT")

        print(
            f"{sigma + 'mm':<8} | {cfg:<16} | {n_runs:<2} | {sw_str:<10} | {rate_str:<10} | "
            f"{mod_ok_str:<6} | {mod_lat_str:<14} | {mod_t_ball_str:<16} | "
            f"{lrg_lat_str:<14} | {rev_ok_str:<6} | {rev_lat_str:<14}"
        )

print("-" * len(header))
EOF
