# Guia de Execução dos Experimentos e Ablações (`experiments/`)

Este diretório contém a infraestrutura de benchmark, arquivos de configuração de ablação, o logger CSV desacoplado e os roteiros automatizados para avaliação experimental do sistema **OxeBots (SSL-EL)**.

---

## 1. Pré-requisitos: O que precisa estar aberto?

| Ferramenta | Precisa abrir? | Por quê? |
| :--- | :---: | :--- |
| **grSim** (Simulador) | **SIM** | Simula a física dos robôs/bola e publica os pacotes de visão (`224.5.23.2:10020`). |
| **SSL Game Controller** | **NÃO (deixe fechado!)** | Os scripts `e1_scenario.py`, `e1b_scenario.py`, `e2_scenario.py` e `e3_scenario.py` emulam o árbitro e injetam a sequência legal do GC (`INIT_HALT -> INIT_STOP -> FORCE_START ...`) automaticamente. Se o Game Controller externo estiver aberto transmitindo ao mesmo tempo, ele disputará comandos com o script. |
| **RViz2 / Groot2** | **NÃO** | Os runners sobem toda a pilha ROS 2 em modo *headless* (`use_rviz:=False` / `rviz_team:=none`). |

### Checklist rápido das portas no `grSim`
Certifique-se de que no menu de configuração do `grSim` (`Communication`) as portas estejam no padrão do repositório:
* **Vision multicast address**: `224.5.23.2` | **Vision multicast port**: `10020`
* **Command listen port**: `20011` (e/ou `Simulator control port`: `10300`)
* **Blue team control port**: `10301`
* **Yellow team control port**: `10302`
* **Quantidade de robôs**: 3 Azuis (IDs `0`, `1`, `2`) e 3 Amarelos (IDs `0`, `1`, `2`) ativos em campo.

---

## 2. Estrutura do Diretório `experiments/`

```text
experiments/
├── README.md                              # Este guia de orientação
├── benchmark_logger.py                    # Logger CSV passivo (6 tópicos -> tabela única)
├── audit_existing.py                      # Auditoria de logs e helpers estatísticos
├── summarize_results.py                   # Consolidador E1a/E1b/E2 (Holm + Cliff) / E3 (R/NR)
├── configs/
│   ├── default_benchmark.yaml             # Configuração base com todos os parâmetros expostos
│   ├── e1_a_unprotected.yaml              # E1 Config A: enable_safety_gate=false, use_reactive_preemption=false
│   ├── e1_b_preemption_only.yaml          # E1 Config B: enable_safety_gate=false, use_reactive_preemption=true
│   ├── e1_c_full.yaml                     # E1 Config C: enable_safety_gate=true,  use_reactive_preemption=true
│   ├── e1b_no_gate.yaml                   # E1b: injeção de falhas F1-F4 sem Safety Gate
│   ├── e1b_with_gate.yaml                 # E1b: injeção de falhas F1-F4 com Safety Gate
│   ├── e2_0_greedy.yaml                   # E2 Config 0: hysteresis=0.0, time_hysteresis=0.0
│   ├── e2_1_cost_only.yaml                # E2 Config 1: hysteresis=0.6, time_hysteresis=0.0
│   ├── e2_2_time_only.yaml                # E2 Config 2: hysteresis=0.0, time_hysteresis=0.5
│   ├── e2_3_dual_calibrated.yaml          # E2 Config 3: hysteresis=0.6, time_hysteresis=0.5
│   ├── e2_4_dual_legacy.yaml              # E2 Config 4: hysteresis=2.5, time_hysteresis=2.0 (Lock-In)
│   ├── e3_static.yaml                     # E3 Baseline: role_allocation_mode="static"
│   ├── e3_dyn_nb.yaml                     # E3 Ablação: dynamic + bypass_hysteresis_on_loss=false
│   └── e3_dynamic.yaml                    # E3 Proposto: dynamic + bypass_hysteresis_on_loss=true
├── e1/
│   ├── e1_scenario.py                     # Roteiro determinístico de 38 s (Safety Gate & Preempção)
│   └── run_e1.sh                          # Runner em lote do E1 (A, B, C)
├── e1b/
│   ├── e1b_scenario.py                    # Injeção de falhas adversariais F1-F4
│   └── run_e1b.sh                         # Runner em lote do E1b (no_gate vs. with_gate)
├── e2/
│   ├── e2_scenario.py                     # Roteiro determinístico de ~59 s (Ruído + Histerese Dupla)
│   └── run_e2.sh                          # Runner em lote do E2 (sigmas, políticas, seed por run)
├── e3/
│   ├── e3_scenario.py                     # Roteiro determinístico de ~63 s (Tolerância a Falhas 3->2->1)
│   └── run_e3.sh                          # Runner em lote do E3 (static, dyn-nb, dynamic × R/NR)
└── results/                               # CSVs brutos, eventos e summary/ (summary_all.json)
```

---

## 3. Como Rodar o Experimento E1 (Safety Gate e Preempção Reativa — 38 s)

Com apenas o **`grSim` aberto** (e o Game Controller **fechado**), execute a partir da raiz do workspace:

* **Smoke test rápido (1 repetição de A, B e C — ~2 min no total)**:
  ```bash
  ./experiments/e1/run_e1.sh 1
  ```
* **Bateria determinística com `N` repetições (ex.: 2)**:
  ```bash
  ./experiments/e1/run_e1.sh 2
  ```
* **Modo Partida Completa (`match:=True`, Azul vs. Amarelo ativos)**:
  ```bash
  ./experiments/e1/run_e1.sh 2 --match
  ```

### Sequência de estados do E1 (38 s no total, `--duration 40` no logger)
1. `INIT_HALT` (`1 s`) $\rightarrow$ `INIT_STOP` (`2 s`): setup oficial do SSL Game Controller.
2. `NORMAL_PLAY_1` via `FORCE_START` (`10 s`): jogo corrido + sprint nos últimos `2.5 s` rumo à bola.
3. `STOP` principal (`10 s`): avaliação do teto de `0.75 m/s`, clamp radial de `500 mm` e recuo via D\*.
4. `NORMAL_PLAY_2` via `FORCE_START` (`10 s`): bola posicionada próxima à borda da área adversária (`x = 1640..1660 mm, y = 0`) com o atacante alinhado atrás para estressar a proteção de área de defesa, seguido de sprint nos últimos `2.5 s`.
5. `HALT` final (`5 s`): parada imediata a partir de `NORMAL_PLAY_2`.

---

## 3b. Como Rodar o Experimento E1b (Injeção de Falhas F1–F4 — Safety Gate)

Compara `no_gate` (`e1b_no_gate.yaml`) vs. `with_gate` (`e1b_with_gate.yaml`) sob quatro classes de falha injetadas (`F1`: excesso de velocidade em `STOP`; `F2`: perda de visão/watchdog; `F3`: perda de Game Controller; `F4`: tentativa de chute proibido em `HALT`):

```bash
./experiments/e1b/run_e1b.sh 10
```

Os arquivos são gravados em `experiments/results/e1b/{no_gate,with_gate}/run_XX.csv` + `run_XX_faults.json`.

---

## 4. Como Rodar o Experimento E2 (Ruído de Percepção + Ablação da Histerese Dupla — ~65 s/run)

Com apenas o **`grSim` aberto** (e o Game Controller **fechado**), execute a partir da raiz do workspace:

* **Flags disponíveis em `run_e2.sh`**:
  * `[N]`: número de repetições por combinação `(sigma, política)` (padrão: `1`).
  * `--sigmas "0 5 10"`: desvios padrão $\sigma \in \{0, 5, 10\}\text{ mm}$ de ruído gaussiano $\mathcal{N}(0, \sigma^2)$ injetado na Fase 1 em $(x, y)$ de robôs e bola pelo `game_observer_node`.
  * `--policies "greedy cost_only time_only dual_calibrated dual_legacy"`: subconjunto de políticas a executar.
  * `--output-suffix "_pilot"`: grava em `experiments/results/e2_pilot/` sem misturar com os dados oficiais.
  * `--dry-run`: valida argumentos, YAMLs e comandos sem exigir `grSim`/ROS.
* **Semente por execução**: cada rodada recebe `perception_noise_seed = 1000 * SIGMA + RUN_INDEX` via `ros2 launch` e grava o evento `NOISE_SEED_<n>` em `run_XX_events.csv`.
* **Preservação de dados anteriores**: `results/e2/sigma_0mm` nunca é sobrescrito ao rodar `--sigmas "10 20"`. Ao rodar `sigma > 0` na pasta oficial (sem `--output-suffix`), resultados antigos de `sigma_10mm` / `sigma_20mm` são arquivados automaticamente via `git mv` em `experiments/results/e2_old_fixed_seed/`.

Exemplos:
```bash
# Piloto rápido (greedy, sigma=20 mm, N=5) gravando em results/e2_pilot/
./experiments/e2/run_e2.sh 5 --sigmas "20" --policies "greedy" --output-suffix "_pilot"

# Bateria oficial apenas para sigma=5 mm (N=10, todas as 5 políticas, preserva sigma_0mm e sigma_10mm)
./experiments/e2/run_e2.sh 10 --sigmas "5"
```

### O que o Experimento E2 avalia em cada rodada (~59 s, `--duration 62` no logger)
1. **Setup Legal do SSL GC (`3 s`)**: `INIT_HALT` (`1 s`) $\rightarrow$ `INIT_STOP` (`2 s`).
2. **Fase 1 — Estresse de Fronteira / Chattering sob Ruído (`0 s` a `30 s` de `NORMAL_PLAY`, 5 episódios de `6 s`)**:
   * Robôs de linha ID 1 e ID 2 posicionados simetricamente em `(-0.65, +0.70)` e `(-0.65, -0.70)`, bola na bissetriz `(+0.45, 0.00)` com impulsos controlados (`0.65 m/s`) e ruído gaussiano $\mathcal{N}(0, \sigma^2)$ no `game_observer_node`. Mede trocas espúrias (`SW_P1`) e taxa por minuto (`SW/MIN`). *(A métrica `dist_p1_m` foi removida por ser inflada pelo jitter de ruído de percepção.)*
3. **Fase 2A — Troca Legítima Moderada (`t = 30 s` a `42 s`, evento `LEGIT_SWITCH_MODERATE`, ruído desligado)**:
   * Atacante atual posicionado a $r_{\text{att}} = 1.10\text{ m}$ da bola e defensor a $r_{\text{def}} = 0.45\text{ m}$ ($\Delta r = 0.65\text{ m} \implies \Delta C = 1.30$: acima do limiar calibrado de `0.60`, porém abaixo do limiar legado de `2.50`), comprovando o **Lock-In** de `e2_4_dual_legacy`.
4. **Fase 2B — Troca Legítima Ampla + Rebote em 0.8 s (`t = 42 s` a `56 s`, eventos `LEGIT_SWITCH_LARGE` e `LEGIT_REVERSAL_08S`)**:
   * Atacante atual posicionado a $r_{\text{att}} \approx 2.53\text{ m}$ e defensor a $r_{\text{def}} = 0.50\text{ m}$ ($\Delta C \approx 4.1 > 2.5$), seguido de um rebote de bola aos `0.8 s` a `0.45 m` do novo defensor para medir a retenção imposta pelo período refratário (`time_hysteresis`: `0.5 s` vs. `2.0 s`).

---

## 5. Como Rodar o Experimento E3 (Tolerância a Falhas: Degradação 3 -> 2 -> 1 Robôs — ~63 s/run)

Com apenas o **`grSim` aberto** (e o Game Controller **fechado**), execute a partir da raiz do workspace:

* **Bateria completa (3 modos: `static`, `dyn-nb`, `dynamic` × 2 variantes: `R`, `NR` × `N=10`)**:
  ```bash
  ./experiments/e3/run_e3.sh 10 --modes "static dyn-nb dynamic" --variants "R NR"
  ```
* **Dry-run sem grSim**:
  ```bash
  ./experiments/e3/run_e3.sh 1 --dry-run
  ```

Os arquivos são salvos em `experiments/results/e3/<modo>/<R|NR>/run_XX.csv` e `run_XX_events.csv`. O modo `dyn-nb` usa `e3_dyn_nb.yaml` e passa explicitamente `bypass_hysteresis_on_loss:=false` ao `role_assigner_node`.

### O que o Experimento E3 avalia em cada rodada (~63 s, `--duration 66` no logger)
1. **Setup Legal do SSL GC (`3 s`)**: `INIT_HALT` (`1 s`) $\rightarrow$ `INIT_STOP` (`2 s`).
2. **Fase 1 — Operação Nominal com 3 Robôs (`0 s` a `20 s` de `NORMAL_PLAY`)**:
   * Goleiro (ID 0) em `(-1.95, 0.0)`, robôs de linha (IDs 1 e 2) em `(-0.80, ±0.45)`, bola em `(+0.30, +0.20)`.
3. **Fase 2 — Perda do Atacante: Degradação 3 $\rightarrow$ 2 Robôs (`20 s` a `40 s`, evento `FAIL_3_TO_2`)**:
   * **Variante `R` (com reposicionamento)**: remove o atacante atual (`turnon=False` + slot fora do campo) e reposiciona a bola `0.35 m` à frente do sobrevivente, gravando `R_DELTA_J_<valor>`.
   * **Variante `NR` (sem reposicionamento)**: remove o atacante sem tocar na bola. Verifica $J = 2r + (1 - \cos\phi)$ e garante $\Delta J = J_{\text{att}} - J_{\text{surv}} < \Delta J_{\min} = 0.6$ (gravando `NR_DELTA_J_<valor>` e abortando se $\Delta J \ge 0.6$), para que apenas o bypass de perda (`dynamic`) dispare a troca enquanto `dyn-nb` fica bloqueado pela histerese (runs que nunca trocam são contabilizados como dados censurados).
   * Avalia latência de realocação (`realloc_3_2_ms`), cobertura de ataque (`att_cov_p2_pct`) e tempo até a bola `< 250 mm` (`t_ball_p2_ms`).
4. **Fase 3 — Segunda Falha: Degradação 2 $\rightarrow$ 1 Robô (`40 s` a `60 s`, evento `FAIL_2_TO_1`)**:
   * Remove o segundo robô de linha sobrevivente, restando **apenas o goleiro (ID 0)** dentro da área (`-1.95, 0.00`) com a bola em `(-0.30, 0.00)`. Comprova a promoção do goleiro a `attacker` solo em `dynamic`/`dyn-nb` vs. retenção na área em `static`, além de `ghost_cmd = 0` e `P99` de `tick_duration_us`.

---

## 5b. Consolidação Estatística (`summarize_results.py`)

Para regenerar `experiments/results/summary/summary_all.json`, `e2_mann_whitney.csv` (com correção de Holm nos 24 testes e $\delta$ de Cliff) e `e3_role_timelines.csv`:

```bash
PYTHONPATH=. python3 experiments/summarize_results.py
```

---

## 6. Colunas dos CSVs Gerados (`experiments/results/{e1,e2,e3}/.../run_XX.csv`)

| Coluna | Descrição |
| :--- | :--- |
| `timestamp_ms` | Timestamp epoch em milissegundos. |
| `tick_duration_us` | Tempo de execução do `StrategyNode::tickOnce()` em microssegundos ($\mu\text{s}$). |
| `gc_state` | Fase atual no `GameState` (`RUN`, `STOP`, `HALT`, `BALL_PLACEMENT`, etc.). |
| `active_robots_count` | Número de robôs aliados visíveis em `/game_data`. |
| `robot_id` | ID do robô (`0`, `1`, `2`). |
| `role` | Papel atual (`goalkeeper`, `attacker`, `defender`, `idle`). |
| `x`, `y` | Posição do robô no campo em milímetros (`mm`). |
| `v_cmd` | Velocidade linear comandada pelo controlador (`m/s`). |
| `v_meas` | Velocidade linear medida pela visão (`m/s`, filtrada em janela deslizante + mediana). |
| `viol_speed_stop` | `1` se `gc_state == STOP` e (`v_cmd > 0.751` ou `v_meas > 0.751`), senão `0`. |
| `viol_defense_area` | `1` se robô de linha invadir área de defesa (ou goleiro invadir área adversária), senão `0`. |
| `viol_ball_radius` | `1` se em `STOP`/reinício adversário e `dist(robô, bola) < 500 mm`, senão `0`. |
| `ghost_cmd` | `1` se houver comando de movimento para robô ausente da visão, senão `0`. |
