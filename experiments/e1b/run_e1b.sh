#!/usr/bin/env bash
# ==============================================================================
# Runner em Lote do Experimento E1b (Injeção de Falhas F1-F4, com/sem Safety Gate)
#
# Uso:
#   ./experiments/e1b/run_e1b.sh [N]
# ==============================================================================

set -eo pipefail

if [ ! -f /.dockerenv ] && command -v docker >/dev/null 2>&1; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    WS_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
    CONTAINER_NAME=$(docker ps --filter "label=devcontainer.local_folder=$WS_ROOT" --format "{{.Names}}" | head -n 1)
    if [ -z "$CONTAINER_NAME" ]; then
        CONTAINER_NAME=$(docker ps --format "{{.Names}}" | grep -E "software_ws|blackburn" | head -n 1)
    fi
    if [ -n "$CONTAINER_NAME" ]; then
        echo "[E1b] Redirecionando execução para o DevContainer ($CONTAINER_NAME)..."
        exec docker exec "$CONTAINER_NAME" bash -c "cd /software_ws && /software_ws/experiments/e1b/run_e1b.sh $*"
    fi
fi

REPS="${1:-10}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WS_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${WS_DIR}"

if [ -f "/opt/ros/jazzy/setup.bash" ]; then
    source /opt/ros/jazzy/setup.bash
elif [ -f "/opt/ros/humble/setup.bash" ]; then
    source /opt/ros/humble/setup.bash
fi

if [ -f "${WS_DIR}/install/setup.bash" ]; then
    source "${WS_DIR}/install/setup.bash"
else
    echo "[ERRO] install/setup.bash não encontrado." >&2
    exit 1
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
    pkill -f "e1b_scenario.py" 2>/dev/null || true
    LAUNCH_PID=""
    LOGGER_PID=""
    SCENARIO_PID=""
}

trap cleanup_round EXIT INT TERM

echo "=================================================================="
echo " Experimento E1b — Injeção de Falhas F1-F4 (N=${REPS})"
echo "=================================================================="

python3 - << 'EOF'
import sys
from experiments.e1.e1_scenario import read_vision
sender_ip, ball_mm, blues, yellows = read_vision()
if sender_ip is None and not blues and not yellows:
    print("[AVISO] Nenhum pacote multicast do SSL-Vision/grSim detectado em 224.5.23.2:10020!")
    sys.exit(2)
print(f"[OK] Visão detectada de {sender_ip} (azuis={len(blues)}, amarelos={len(yellows)})")
EOF

CONFIG_KEYS=("no_gate" "with_gate")
declare -A CONFIG_YAMLS=(
    ["no_gate"]="experiments/configs/e1b_no_gate.yaml"
    ["with_gate"]="experiments/configs/e1b_with_gate.yaml"
)

for cfg in "${CONFIG_KEYS[@]}"; do
    yaml_path="${CONFIG_YAMLS[$cfg]}"
    out_dir="${WS_DIR}/experiments/results/e1b/${cfg}"
    mkdir -p "${out_dir}"

    for ((run_idx=1; run_idx<=REPS; run_idx++)); do
        run_tag=$(printf "%02d" "${run_idx}")
        seed=$((1000 + run_idx))
        csv_out="${out_dir}/run_${run_tag}.csv"
        events_out="${out_dir}/run_${run_tag}_events.csv"
        faults_out="${out_dir}/run_${run_tag}_faults.json"

        echo ""
        echo "------------------------------------------------------------------"
        echo " [E1b] Config ${cfg} — Execução ${run_tag}/${REPS} (seed=${seed})"
        echo "------------------------------------------------------------------"

        cleanup_round

        ROS_DOMAIN_ID=0 ros2 launch oxebots_bringup ssl-new.launch.py \
            team_color:=blue use_rviz:=False require_gc:=True \
            config_file:="${WS_DIR}/${yaml_path}" > "/tmp/e1b_launch_${cfg}_${run_tag}.log" 2>&1 &
        LAUNCH_PID=$!

        sleep 4

        ROS_DOMAIN_ID=0 python3 "${WS_DIR}/experiments/benchmark_logger.py" \
            --output "${csv_out}" \
            --duration 130 &
        LOGGER_PID=$!

        ROS_DOMAIN_ID=0 PYTHONPATH="${WS_DIR}:${PYTHONPATH:-}" python3 "${WS_DIR}/experiments/e1b/e1b_scenario.py" \
            --events-output "${events_out}" \
            --faults-output "${faults_out}" \
            --seed "${seed}"
        SCENARIO_PID=""

        wait "${LOGGER_PID}" 2>/dev/null || true
        LOGGER_PID=""

        cleanup_round
        sleep 1
    done
done

echo "[E1b] Coleta finalizada."
