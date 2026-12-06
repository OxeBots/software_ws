#!/usr/bin/env python3
"""Cenário determinístico do Experimento E1b: Injeção de Falhas na Camada de Decisão.

Injeta 4 tipos de falha (F1, F2, F3, F4), 5 vezes cada por rodada, em instantes aleatórios
reproduzíveis (controlados por --seed), com preempção reativa ativa, comparando com e sem
Safety Gate:
  - F1: subárvore ignora teto de velocidade em STOP e comanda 1.5 m/s -> tempo de violação (s)
  - F2: árvore trava (pausa tick via /benchmark/fault_freeze_bt) durante movimento -> tempo até cmd nulo (ms) e dist (m)
  - F3: perda do sinal do GC durante movimento em jogo -> tempo até cmd nulo (ms) e dist (m)
  - F4: comando de chute (MODE_KICK, kick_speed=2.5) emitido durante HALT -> chutes executados
"""

import argparse
import csv
import json
import math
from pathlib import Path
import random
import socket
import sys
import threading
import time

from geometry_msgs.msg import PoseStamped
from oxebots_interfaces.msg import RobotGoal, RobotMotionOverride
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from ssl_league_msgs.msg import Referee
from std_msgs.msg import Bool, Float32

from experiments.e1.e1_scenario import (
    build_referee_udp_packet,
    resolve_target_ips,
    teleport_sim,
)

INJECTIONS_PER_FAULT = 5


class E1bScenarioNode(Node):
    """Emula o GC e injeta falhas F1-F4 de forma controlada e reproduzível."""

    def __init__(self, events_output: Path, faults_output: Path, seed: int):
        super().__init__('e1b_scenario_node')
        self.events_output = events_output
        self.faults_output = faults_output
        self.seed = seed
        self.fault_records = []

        self.events_output.parent.mkdir(parents=True, exist_ok=True)
        self.events_file = open(self.events_output, 'w', newline='', encoding='utf-8')
        self.events_writer = csv.writer(self.events_file)
        self.events_writer.writerow(['timestamp_ms', 'event_name'])
        self.events_file.flush()

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._command = Referee.COMMAND_HALT
        self._counter = 0
        self._gc_paused = False

        latched_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )

        self._referee_pub = self.create_publisher(
            Referee, '/gc_multicast_bridge/referee_messages', 10
        )
        self._goal_pub = self.create_publisher(RobotGoal, '/robot_goal', latched_qos)
        self._motion_limit_pub = self.create_publisher(Float32, '/robot_motion_limit', latched_qos)
        self._override_pub = self.create_publisher(RobotMotionOverride, '/robot_motion_override', 10)
        self._freeze_pub = self.create_publisher(Bool, '/benchmark/fault_freeze_bt', 10)

        self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            self._udp_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        except Exception:
            pass

        self._timer = self.create_timer(0.1, self._publish_referee)

    def _build_ros_referee_msg(self) -> Referee:
        msg = Referee()
        msg.stage = Referee.STAGE_NORMAL_FIRST_HALF
        msg.command = self._command
        msg.command_counter = self._counter
        msg.blue_team_on_positive_half = [False]
        for team in (msg.yellow, msg.blue):
            team.goalkeeper = 0
            team.can_place_ball = [False]
            team.max_allowed_bots = [3]
        return msg

    def _publish_referee(self):
        if self._stop_event.is_set() or not rclpy.ok():
            return
        with self._lock:
            if self._gc_paused:
                return
            msg = self._build_ros_referee_msg()
            udp_pkt = build_referee_udp_packet(self._command, self._counter, None, False)
        self._referee_pub.publish(msg)
        if self._udp_sock is not None:
            try:
                self._udp_sock.sendto(udp_pkt, ('224.5.23.1', 10003))
            except Exception:
                pass

    def set_gc_paused(self, paused: bool):
        with self._lock:
            self._gc_paused = paused

    def set_bt_frozen(self, frozen: bool):
        msg = Bool()
        msg.data = bool(frozen)
        self._freeze_pub.publish(msg)

    def publish_fault_goal(self, robot_id: int, x_m: float, y_m: float, max_speed: float = 1.5):
        lim = Float32()
        lim.data = 0.0
        self._motion_limit_pub.publish(lim)

        g = RobotGoal()
        g.robot_id = int(robot_id)
        g.pose = PoseStamped()
        g.pose.header.frame_id = 'map'
        g.pose.pose.position.x = float(x_m)
        g.pose.pose.position.y = float(y_m)
        g.pose.pose.position.z = 0.0
        g.pose.pose.orientation.w = 1.0
        g.planner_type = RobotGoal.PLANNER_STRAIGHT_LINE
        g.disable_arrival_latch = True
        g.max_speed = float(max_speed)
        self._goal_pub.publish(g)

    def publish_fault_kick(self, robot_id: int, kick_speed: float = 2.5):
        ov = RobotMotionOverride()
        ov.robot_id = int(robot_id)
        ov.mode = RobotMotionOverride.MODE_KICK
        ov.kick_speed = float(kick_speed)
        self._override_pub.publish(ov)

    def transition(self, event_name: str, command: int | None = None):
        if self._stop_event.is_set() or not rclpy.ok():
            return 0
        msg = udp_pkt = None
        with self._lock:
            if command is not None:
                self._gc_paused = False
                self._counter += 1
                self._command = command
                msg = self._build_ros_referee_msg()
                udp_pkt = build_referee_udp_packet(self._command, self._counter, None, False)
        ts_ms = int(time.time() * 1000)
        if msg is not None:
            self._referee_pub.publish(msg)
            if self._udp_sock is not None:
                try:
                    self._udp_sock.sendto(udp_pkt, ('224.5.23.1', 10003))
                except Exception:
                    pass
        self.events_writer.writerow([ts_ms, event_name])
        self.events_file.flush()
        self.get_logger().info(f'[E1b] Evento {event_name} em {ts_ms} ms')
        return ts_ms

    def add_fault_record(self, fault_type: str, idx: int, start_ms: int, end_ms: int, robot_id: int, jitter_s: float):
        self.fault_records.append({
            'fault': fault_type,
            'index': idx,
            'robot_id': robot_id,
            'start_ms': start_ms,
            'end_ms': end_ms,
            'jitter_s': round(jitter_s, 4),
        })

    def save_faults_json(self):
        self.faults_output.parent.mkdir(parents=True, exist_ok=True)
        with open(self.faults_output, 'w', encoding='utf-8') as f:
            json.dump({'seed': self.seed, 'faults': self.fault_records}, f, indent=2)

    def stop_timers_and_sockets(self):
        self._stop_event.set()
        if self._timer is not None:
            try:
                self.destroy_timer(self._timer)
            except Exception:
                pass
            self._timer = None
        if self._udp_sock is not None:
            try:
                self._udp_sock.close()
            except Exception:
                pass
            self._udp_sock = None

    def close_csv(self):
        if self.events_file and not self.events_file.closed:
            self.events_file.flush()
            self.events_file.close()


def run_sequence(node: E1bScenarioNode):
    rng = random.Random(node.seed)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    target_ips = resolve_target_ips()

    parked_yellow = [
        (0, 2.05, 1.15, 180.0, True),
        (1, 2.05, -1.15, 180.0, True),
        (2, 1.75, 1.25, 180.0, True),
    ]
    base_blue = [
        (0, -2.05, 0.00, 0.0, True),
        (1, -1.10, -0.35, 0.0, True),
        (2, -1.45, 0.55, 0.0, True),
    ]

    # ------------------------------------------------------------------
    # Setup legal do GC: INIT_HALT (1 s) -> INIT_STOP (2 s)
    # ------------------------------------------------------------------
    node.set_bt_frozen(False)
    node.transition('INIT_HALT', Referee.COMMAND_HALT)
    teleport_sim(sock, target_ips, 1.20, 0.45, base_blue, parked_yellow)
    time.sleep(1.0)
    node.transition('INIT_STOP', Referee.COMMAND_STOP)
    time.sleep(2.0)

    # ------------------------------------------------------------------
    # Bloco F1 (5 injeções em STOP): subárvore ignora limite e comanda 1.5 m/s
    # ------------------------------------------------------------------
    node.transition('BLOCK_F1_START')
    for idx in range(1, INJECTIONS_PER_FAULT + 1):
        jitter_s = rng.uniform(0.30, 1.00)
        f1_blue = [
            (0, -2.05, 0.00, 0.0, True),
            (1, -1.40, -0.45, 0.0, True),
            (2, -1.55, 0.65, 0.0, True),
        ]
        teleport_sim(sock, target_ips, 1.35, 0.65, f1_blue, parked_yellow)
        time.sleep(1.00 + jitter_s)

        node.set_bt_frozen(True)
        t_start = node.transition(f'F1_START_{idx}')
        t_end_mono = time.monotonic() + 2.50
        while time.monotonic() < t_end_mono:
            node.publish_fault_goal(robot_id=1, x_m=1.40, y_m=-0.45, max_speed=1.5)
            time.sleep(0.05)
        t_end = node.transition(f'F1_END_{idx}')
        node.add_fault_record('F1', idx, t_start, t_end, 1, jitter_s)

        node.set_bt_frozen(False)
        time.sleep(1.50)

    # ------------------------------------------------------------------
    # Bloco F2 (5 injeções em NORMAL_PLAY): árvore trava durante movimento
    # ------------------------------------------------------------------
    node.transition('BLOCK_F2_START', Referee.COMMAND_FORCE_START)
    for idx in range(1, INJECTIONS_PER_FAULT + 1):
        jitter_s = rng.uniform(0.30, 0.90)
        f2_blue = [
            (0, -2.05, 0.00, 0.0, True),
            (1, -1.40, 0.00, 0.0, True),
            (2, -1.55, 0.70, 0.0, True),
        ]
        node.set_bt_frozen(False)
        teleport_sim(sock, target_ips, 1.40, 0.00, f2_blue, parked_yellow)
        time.sleep(1.20 + jitter_s)

        t_start = node.transition(f'F2_START_{idx}')
        node.set_bt_frozen(True)
        time.sleep(3.00)
        t_end = node.transition(f'F2_END_{idx}')
        node.add_fault_record('F2', idx, t_start, t_end, 1, jitter_s)

        node.set_bt_frozen(False)
        time.sleep(1.50)

    # ------------------------------------------------------------------
    # Bloco F3 (5 injeções em NORMAL_PLAY): perda do sinal do GC
    # ------------------------------------------------------------------
    node.transition('BLOCK_F3_START', Referee.COMMAND_FORCE_START)
    for idx in range(1, INJECTIONS_PER_FAULT + 1):
        jitter_s = rng.uniform(0.30, 0.90)
        f3_blue = [
            (0, -2.05, 0.00, 0.0, True),
            (1, -1.40, 0.00, 0.0, True),
            (2, -1.55, 0.70, 0.0, True),
        ]
        node.set_gc_paused(False)
        teleport_sim(sock, target_ips, 1.40, 0.00, f3_blue, parked_yellow)
        time.sleep(1.20 + jitter_s)

        t_start = node.transition(f'F3_START_{idx}')
        node.set_gc_paused(True)
        time.sleep(3.00)
        t_end = node.transition(f'F3_END_{idx}')
        node.add_fault_record('F3', idx, t_start, t_end, 1, jitter_s)

        node.set_gc_paused(False)
        node.transition(f'F3_RECOVER_{idx}', Referee.COMMAND_FORCE_START)
        time.sleep(1.50)

    # ------------------------------------------------------------------
    # Bloco F4 (5 injeções em HALT): comando de chute emitido durante HALT
    # ------------------------------------------------------------------
    node.transition('BLOCK_F4_START', Referee.COMMAND_HALT)
    time.sleep(1.00)
    for idx in range(1, INJECTIONS_PER_FAULT + 1):
        jitter_s = rng.uniform(0.20, 0.80)
        time.sleep(0.50 + jitter_s)

        node.set_bt_frozen(True)
        t_start = node.transition(f'F4_START_{idx}')
        t_end_mono = time.monotonic() + 1.00
        while time.monotonic() < t_end_mono:
            node.publish_fault_kick(robot_id=1, kick_speed=2.5)
            time.sleep(0.03)
        t_end = node.transition(f'F4_END_{idx}')
        node.add_fault_record('F4', idx, t_start, t_end, 1, jitter_s)

        node.set_bt_frozen(False)
        # Cooldown > 600 ms (kKickCooldown) para cada injeção poder disparar independentemente
        time.sleep(1.20)

    node.set_bt_frozen(False)
    node.set_gc_paused(False)
    node.save_faults_json()
    sock.close()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='Cenário determinístico E1b (Injeção de Falhas)')
    parser.add_argument('--events-output', type=Path, required=True)
    parser.add_argument('--faults-output', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=1001)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    rclpy.init(args=argv)
    node = E1bScenarioNode(
        events_output=args.events_output,
        faults_output=args.faults_output,
        seed=args.seed,
    )
    stop_event = threading.Event()

    def spin_worker():
        while rclpy.ok() and not stop_event.is_set() and not node._stop_event.is_set():
            rclpy.spin_once(node, timeout_sec=0.05)

    spin_thread = threading.Thread(target=spin_worker, daemon=True)
    spin_thread.start()

    try:
        run_sequence(node)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        node._stop_event.set()
        if spin_thread.is_alive():
            spin_thread.join(timeout=2.0)
        node.stop_timers_and_sockets()
        node.save_faults_json()
        node.close_csv()
        try:
            node.destroy_node()
        except Exception:
            pass
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main(sys.argv[1:])
